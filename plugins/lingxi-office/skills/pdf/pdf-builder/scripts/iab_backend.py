"""Synchronous audit-page facade over Browser Skill's existing CDP APIs.

No PDF-specific wire protocol or browser launch. Each document uses an ordinary
IAB target in the host-injected Session. PDF bytes come from Browser.export_to_pdf.
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import importlib
import json
import math
import os
from pathlib import Path
import sys
import time
from pdf_execution import current_task


class IabPdfError(RuntimeError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def _scripts_dir():
    override = os.environ.get("PDF_BUILDER_BROWSER_SCRIPTS", "").strip()
    root = os.environ.get("SKILL_PATH", "").strip()
    # Preserve the host's logical target_skills path (including junctions).
    return (Path(override) if override else
            (Path(root) if root else Path(__file__).absolute().parents[3]) / "browser/scripts")


def _browser_modules():
    scripts = _scripts_dir()
    if not all((scripts / name).is_file() for name in ("core.py", "cdp_http.py", "util.py")):
        raise IabPdfError("IAB_BROWSER_API_MISSING", "Missing host Browser Skill scripts")
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    try:
        modules = tuple(importlib.import_module(name) for name in ("core", "cdp_http", "util"))
        if any(Path(module.__file__).resolve().parent != scripts.resolve() for module in modules):
            raise ImportError("Browser module name conflicts with another loaded module")
        return modules
    except Exception as exc:
        raise IabPdfError("IAB_BROWSER_API_UNAVAILABLE", "Cannot load host Browser Skill API",
                          reason=str(exc)) from exc


class IabPdfClient:
    def __init__(self, timeout=30.0):
        raw = os.environ.get("BROWSER_IN_APP_PORT", "").strip()
        session = os.environ.get("SESSION_ID", "").strip()
        if not math.isfinite(timeout) or timeout <= 0:
            raise IabPdfError("IAB_INPUT_INVALID", "timeout must be positive and finite")
        if not raw.isdecimal() or not 0 < int(raw) < 65536 or not session:
            raise IabPdfError("IAB_CONTEXT_MISSING", "IAB requires the host port and SESSION_ID")
        self.core, self.http, self.util = _browser_modules()
        self.transport = self.http.HTTPCDPClient(session_id=session, port=int(raw), target_routing=True)
        self.browser = self.core.Browser(self.transport)
        self.timeout = timeout
        self.timings = {}
        self.cleanup_warnings = []
        self.stopped = False
        self.broken = False
        self.connected = False
        self.target_id = None
        self.operations = []
        self.connection_retries = 0
        self.pending_operation = False
        self.print_retries = 0
        self.recovery_events = []

    def run(self, coroutine, operation='Runtime.evaluate', *, timeout=None):
        if self.stopped or self.broken:
            coroutine.close()
            raise IabPdfError("IAB_CANCELLED" if self.stopped else "IAB_UNAVAILABLE",
                              "No further requests after stop or transport failure")
        started = time.perf_counter()
        limit = self.timeout if timeout is None else timeout
        status = 'pass'
        try:
            self.transport.request_timeout = limit
            return self.util.run_coroutine_threadsafe(coroutine, timeout=limit, cancel_on_timeout=True)
        except self.http.SessionEndedError as exc:
            self.stopped = True
            status = 'cancelled'
            raise IabPdfError("IAB_CANCELLED", str(exc) or 'Host Session ended',
                              operation=operation, retryAllowed=False) from exc
        except (self.http.BrowserConnectionError, TimeoutError) as exc:
            status = 'failed'
            # A refused connection is known not to have reached Main. A timeout
            # is NOT proof that a mutating command (especially print) stopped.
            refused = _connection_refused(exc)
            timed_out = _timed_out(exc)
            self.broken = True
            self.pending_operation = not refused and operation != 'Browser.getVersion'
            raise IabPdfError('IAB_UNAVAILABLE', str(exc) or
                              f'{operation} did not complete within {limit:g}s',
                              operation=operation, exceptionType=type(exc).__name__,
                              elapsedSeconds=round(time.perf_counter()-started,3), timeoutSeconds=limit,
                              targetId=self.target_id, requestMayStillBeRunning=self.pending_operation,
                              requestNotSent=refused, httpRejected=_http_rejected(exc),
                              timedOut=timed_out,
                              retryAllowed=False) from exc
        except self.http.CDPCommandError as exc:
            code = "IAB_EXPORT_UNSUPPORTED" if (
                exc.code == -32601 or "wasn't found" in str(exc)
            ) else "IAB_COMMAND_FAILED"
            status = 'failed'
            raise IabPdfError(code, str(exc) or f'{operation} rejected by host', remoteCode=exc.code,
                              operation=operation, targetId=self.target_id, retryAllowed=False) from exc
        except ValueError as exc:
            status = 'failed'
            raise IabPdfError("IAB_PDF_INVALID", str(exc) or 'Invalid PDF response', operation=operation) from exc
        except Exception as exc:
            status = 'failed'
            raise IabPdfError("IAB_COMMAND_FAILED", str(exc) or type(exc).__name__,
                              operation=operation, exceptionType=type(exc).__name__, targetId=self.target_id) from exc
        finally:
            elapsed = time.perf_counter()-started
            self.timings[operation] = round(self.timings.get(operation, 0)+elapsed, 6)
            self.operations.append({'operation':operation,'status':status,
                                    'elapsedSeconds':round(elapsed,3),'targetId':self.target_id})
            self.operations = self.operations[-64:]

    def call(self, factory, operation, *, timeout=None, deadline=None):
        """One failure -> one read-only probe -> at most one proven-safe resend.

No replay of the entire build. A healthy host does not prove that a timed-out
write/print stopped, so those failures remain terminal after diagnosis.
        """
        if self.stopped or self.broken:
            return self.run(factory(), operation, timeout=timeout)
        try:
            return self.run(factory(), operation, timeout=timeout)
        except IabPdfError as failure:
            if (failure.code != 'IAB_UNAVAILABLE' or self.stopped or
                    failure.details.get('httpRejected') or operation == 'Target.closeTargets'):
                raise
            remaining = (deadline-time.perf_counter()) if deadline is not None else 3.0
            if remaining <= 0:
                failure.details['connectionProbe'] = {'status':'not_run','reason':'recovery time budget exhausted'}
                raise
            probe = self._probe_connection(min(3.0, self.timeout, remaining))
            failure.details['connectionProbe'] = probe
            original = {'code':failure.code, 'reason':str(failure), 'operation':operation}
            self.recovery_events.append({'failedOperation':operation, 'failure':original,
                                         'probe':probe, 'retried':False})
            if probe['status'] == 'cancelled':
                self.stopped = True
                raise IabPdfError('IAB_CANCELLED', probe['reason'], operation=operation,
                                  connectionProbe=probe, previousFailure=original, retryAllowed=False) from failure
            # Only read-only health queries or a proven refusal before dispatch
            # can be replayed. Never infer safety from the probe result alone.
            safe = operation == 'Browser.getVersion' or failure.details.get('requestNotSent') is True
            remaining = (deadline-time.perf_counter()) if deadline is not None else self.timeout
            if (probe['status'] != 'pass' or not safe or remaining <= 0 or
                    self.connection_retries >= 2 or
                    (operation == 'Page.printToPDF' and self.print_retries >= 1)):
                self.broken = True
                raise
            task = current_task.get()
            if task is not None and not task.reserve_connection_retry(printing=operation == 'Page.printToPDF'):
                self.broken = True
                raise
            self.connection_retries += 1
            self.recovery_events[-1]['retried'] = True
            self.broken = False
            self.pending_operation = False
            if operation == 'Page.printToPDF':
                self.print_retries += 1
            # The successful probe already supplies the failed read-only result.
            if operation == 'Browser.getVersion':
                return True
            try:
                return self.run(factory(), operation, timeout=min(timeout or self.timeout, remaining))
            except IabPdfError as retry_failure:
                retry_failure.details.update(connectionProbe=probe, previousFailure=original,
                                             retryAttempted=True, retryAllowed=False)
                self.broken = True
                raise

    def _probe_connection(self, timeout):
        """Probe the same host/session route, without session_start or page changes."""
        started = time.perf_counter()
        try:
            probe = IabPdfClient(timeout=timeout)
            healthy = probe.run(probe.browser.is_healthy(), 'Browser.getVersion', timeout=timeout)
            return {'status':'pass' if healthy else 'fail', 'operation':'Browser.getVersion',
                    'elapsedSeconds':round(time.perf_counter()-started,3)}
        except IabPdfError as exc:
            return {'status':'cancelled' if exc.code == 'IAB_CANCELLED' else 'fail',
                    'operation':'Browser.getVersion','reason':str(exc), 'errorCode':exc.code,
                    'elapsedSeconds':round(time.perf_counter()-started,3)}
        finally:
            self.timings['connection_probe_seconds'] = self.timings.get('connection_probe_seconds',0) + time.perf_counter()-started

    def check_connection(self):
        """Existing session_start + Browser.getVersion; does not probe PDF export."""
        if self.stopped or self.broken:
            raise IabPdfError('IAB_CANCELLED' if self.stopped else 'IAB_UNAVAILABLE',
                              'Client is terminal after failed recovery; inspect the saved diagnostics',
                              retryAllowed=False)
        if not self.connected:
            started = time.perf_counter()
            deadline = started + min(self.timeout, 10.0)
            try:
                self._connect_step(self.transport.session_start, 'session_start', deadline)
                healthy = self._connect_step(self.browser.is_healthy, 'Browser.getVersion', deadline)
                if not healthy:
                    raise IabPdfError('IAB_UNAVAILABLE', 'Browser health check returned false',
                                      operation='Browser.getVersion', retryAllowed=False)
                self.connected = True
            except IabPdfError:
                self.broken = True
                raise
            finally:
                self.timings['connect_seconds'] = time.perf_counter()-started
        return {"transport": "iab", "exportMethod": "Page.printToPDF", "exportStatus": "unverified"}

    def _connect_step(self, factory, operation, deadline):
        remaining = deadline-time.perf_counter()
        if remaining <= 0:
            raise IabPdfError('IAB_UNAVAILABLE', 'Connection recovery time budget exhausted',
                              operation=operation, retryAllowed=False)
        return self.call(factory, operation, timeout=min(3.0, remaining), deadline=deadline)

    @contextmanager
    def page(self, html_path=None):
        if html_path is not None and not Path(html_path).is_file():
            raise IabPdfError("IAB_INPUT_INVALID", "HTML source does not exist")
        self.check_connection()
        target = None
        try:
            started = time.perf_counter()
            created = self.call(lambda: self.transport.send.Target.createTarget(params={"url": "about:blank"}), 'Target.createTarget')
            value = created.get("targetId")
            if isinstance(value, bool) or not str(value).isdecimal() or int(value) <= 0:
                raise IabPdfError("IAB_RESPONSE_INVALID", "IAB did not return a logical targetId")
            target = str(value)
            self.target_id = target
            self.call(lambda: self.browser.attach_to_target(target), 'Target.attachToTarget')
            self.timings["create_seconds"] = time.perf_counter() - started
            yield IabPdfPage(self)
        finally:
            if target is not None and not self.stopped and not self.broken:
                try:
                    self.run(self.browser.close_provider_targets([target]), 'Target.closeTargets')
                except Exception as exc:
                    self.cleanup_warnings.append({"code": "IAB_TARGET_CLEANUP_FAILED", "message": str(exc)})
            elif target is not None:
                self.cleanup_warnings.append({'code':'IAB_TARGET_CLEANUP_DEFERRED','targetId':target,
                    'message':'Transport stopped/unavailable; target left to host lifecycle, no other tabs closed'})
            # Do not end the host Session, which may own other Browser operations.


_NO_ARG = object()


class _CdpSession:
    def __init__(self, page):
        self.page = page

    def send(self, method, params=None):
        domain, name = method.split(".", 1)
        sender = getattr(getattr(self.page.client.transport.send, domain), name)
        return self.page.client.call(lambda: sender(params=params or {}, session_id=self.page.browser._session_id), method)

    def detach(self):
        pass  # Audit facade only; the ordinary temporary target closes as a unit.


class IabPdfPage:
    def __init__(self, client):
        self.client = client
        self.browser = client.browser
        self.context = self

    def new_cdp_session(self, _page):
        return _CdpSession(self)

    def evaluate(self, script, arg=_NO_ARG):
        expression = script if arg is _NO_ARG else f"({script})({json.dumps(arg, ensure_ascii=False)})"
        return self.client.call(lambda: self.browser.evaluate(expression, timeout=self.client.timeout, await_promise=True), 'Runtime.evaluate')

    def emulate_media(self, *, media):
        _CdpSession(self).send("Emulation.setEmulatedMedia", {"media": media})

    def set_content(self, html, timeout=None):
        self.evaluate("html => {document.open(); document.write(html); document.close();}", html)

    def title(self):
        return self.evaluate("document.title")

    def goto(self, url, *, wait_until="load", timeout=None):
        started = time.perf_counter()
        result = _CdpSession(self).send("Page.navigate", {"url": url})
        if result.get("errorText"):
            raise IabPdfError("IAB_LOAD_FAILED", "HTML navigation failed", reason=result["errorText"])
        deadline = time.monotonic() + (timeout / 1000 if timeout else self.client.timeout)
        while True:
            state = self.evaluate("({url:location.href, state:document.readyState})")
            if state and state.get("url") == url and state.get("state") == "complete":
                break
            if time.monotonic() >= deadline:
                raise IabPdfError("IAB_TIMEOUT", "HTML loading did not complete")
            time.sleep(0.025)
        self.client.timings["load_seconds"] = time.perf_counter() - started

    def pdf(self, *, path, print_background=True, prefer_css_page_size=True):
        destination = Path(path)
        if os.path.lexists(destination):
            raise FileExistsError("Refusing to overwrite an existing PDF")
        # Retain audit readiness previously provided by the native-print PoC.
        self.evaluate("""(async () => {
          await document.fonts.ready;
          await Promise.all(Array.from(document.images).map(image => image.decode()));
          return true;
        })()""")
        started = time.perf_counter()
        # The existing Browser Skill API owns CDP dispatch and Base64 decoding.
        data = self.client.call(lambda: self.browser.export_to_pdf({
            "printBackground": print_background, "preferCSSPageSize": prefer_css_page_size,
            "paperWidth": 210 / 25.4, "paperHeight": 297 / 25.4,
            "marginTop": 0, "marginBottom": 0, "marginLeft": 0, "marginRight": 0,
            "transferMode": "ReturnAsBase64",
        }), 'Page.printToPDF')
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as output:
            output.write(data)
        self.client.timings["export_seconds"] = time.perf_counter() - started


def _connection_refused(exc):
    seen = set()
    while isinstance(exc, BaseException) and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, ConnectionRefusedError) or getattr(exc, 'errno', None) in (errno.ECONNREFUSED, 10061):
            return True
        exc = getattr(exc, 'reason', None) or exc.__cause__
    return False


def _timed_out(exc):
    seen = set()
    while isinstance(exc, BaseException) and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, TimeoutError):
            return True
        exc = getattr(exc, 'reason', None) or exc.__cause__
    return False


def _http_rejected(exc):
    import urllib.error
    seen = set()
    while isinstance(exc, BaseException) and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, urllib.error.HTTPError):
            return exc.code not in (502,503,504)
        exc = getattr(exc, 'reason', None) or exc.__cause__
    return False
