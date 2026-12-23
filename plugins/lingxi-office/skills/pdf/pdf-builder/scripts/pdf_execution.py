"""Workspace checks and bounded build recovery; no browser or permission changes.

The host supplies WORKSPACE_DIR. Without it, standalone/offline callers retain
their existing paths; this is not a replacement for Main's navigation policy.
"""
from contextvars import ContextVar
import errno
import hashlib
import json
import os
from pathlib import Path

current_task = ContextVar('pdf_execution_task', default=None)


def within(path, root):
    return Path(path).resolve().is_relative_to(root.resolve())


def workspace():
    value = os.environ.get('WORKSPACE_DIR', '').strip()
    if not value:
        return None
    root = Path(value).expanduser()
    if not root.is_absolute() or not root.is_dir():
        raise ValueError('Host WORKSPACE_DIR must name an existing absolute directory')
    return root.resolve()


class TaskBudget:
    """Persist limits across build processes/output names in one host task.

Keyed by host run/group and the source path, under the host workspace (not the
caller-selected validate directory). This is a workflow guard, not an adversarial
tool authorization mechanism. No user Session value is written to the file.
    """
    def __init__(self, root, html):
        identity = '\n'.join([os.environ.get('SESSION_ID',''), os.environ.get('GROUP_ID',''),
                              os.path.normcase(str(Path(html).resolve()))])
        key = hashlib.sha256(identity.encode()).hexdigest()[:24]
        folder = root / '.pdf-workflow'
        folder.mkdir(exist_ok=True)
        if folder.is_symlink() or folder.resolve().parent != root.resolve():
            raise ValueError('Workflow state must stay inside the host workspace')
        self.path = folder / (key + '.json')
        self.lock = folder / (key + '.lock')
        self._lock_file = None
        self.state = {'sourceRepairs':0, 'connectionRetries':0, 'printRetries':0, 'lastAction':None}

    def _set_file_lock(self, locked):
        self._lock_file.seek(0)
        if os.name == 'nt':
            import msvcrt
            # The one-byte region may extend beyond EOF. No truncation/deletion.
            msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK if locked else msvcrt.LK_UNLCK, 1)
        elif os.name == 'posix':
            import fcntl
            fcntl.flock(self._lock_file.fileno(), (fcntl.LOCK_EX | fcntl.LOCK_NB) if locked else fcntl.LOCK_UN)
        else:
            raise OSError('Workflow file locking is unsupported on this platform')

    def _acquire_lock(self):
        if self.lock.is_symlink() or (self.lock.exists() and not self.lock.is_file()):
            raise ValueError('Workflow lock must be a regular file; preserve legacy directory locks '
                             'and start a new host task with the updated Skill')
        self._lock_file = self.lock.open('a+b')
        try:
            self._set_file_lock(True)
        except BaseException as error:
            self._lock_file.close()
            self._lock_file = None
            if isinstance(error, OSError) and (
                    error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or
                    getattr(error, 'winerror', None) in (32, 33, 36)):
                raise FileExistsError('Another process holds the PDF task lock; do not start a duplicate build') from error
            raise

    def _release_lock(self):
        if self._lock_file is not None:
            handle = self._lock_file
            try:
                self._set_file_lock(False)
            finally:
                self._lock_file = None
                # Closing also releases the OS lock if explicit unlock fails.
                handle.close()

    def __enter__(self):
        self._acquire_lock()  # File existence is not ownership; the OS arbitrates.
        try:
            if self.path.is_symlink():
                raise ValueError('Workflow state may not be a symlink')
            if self.path.exists():
                self.state = json.loads(self.path.read_text(encoding='utf-8'))
                self.state.setdefault('printRetries',0)
                for field in ('sourceRepairs','connectionRetries','printRetries'):
                    if type(self.state[field]) is not int or self.state[field] < 0:
                        raise ValueError('Invalid workflow counters')
            previous = self.state.get('lastAction')
            if previous == 'repair_source':
                if self.state['sourceRepairs'] >= 3:
                    raise ValueError('Source repair limit (3) exhausted for this host task')
                self.state['sourceRepairs'] += 1
            elif previous in ('stop', 'deliver', 'running'):
                raise ValueError('Previous build is terminal or unfinished; do not blindly rebuild in this task')
            self.state['lastAction'] = 'running'
            self.save()
            self.token = current_task.set(self)
            return self
        except BaseException:
            self._release_lock()
            raise

    def save(self):
        if self.path.is_symlink():
            raise ValueError('Workflow state may not be a symlink')
        self.path.write_text(json.dumps(self.state, ensure_ascii=False) + '\n', encoding='utf-8')

    def reserve_connection_retry(self, *, printing=False):
        if self.state['connectionRetries'] >= 2 or (printing and self.state.get('printRetries',0) >= 1):
            return False
        self.state['connectionRetries'] += 1
        if printing:
            self.state['printRetries'] = self.state.get('printRetries',0) + 1
        self.save()  # Reserve before sending another request, including on crash.
        return True

    def finish(self, report):
        self.report = report
        self.state['lastAction'] = report['agentAction']['action']
        self.state['lastReport'] = report.get('reportPath')
        self.save()
        report['recoveryBudget'] = {**self.state, 'maxSourceRepairs':3, 'maxConnectionRetries':2,
                                    'maxPrintRetries':1}

    def __exit__(self, *exc):
        current_task.reset(self.token)
        try:
            self._release_lock()
        except OSError as error:
            if hasattr(self,'report'):
                self.report.setdefault('warnings',[]).append({'code':'RECOVERY_LOCK_RELEASE_FAILED',
                                                             'reason':str(error)})
            elif exc[0] is None:
                raise
