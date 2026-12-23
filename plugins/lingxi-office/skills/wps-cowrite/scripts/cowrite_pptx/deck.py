"""Deck：整份演示文稿。取页、整稿读取、批量修改、排版计算、导出与截图。"""

from __future__ import annotations

import re
import uuid
from typing import Any, Mapping, Sequence

from . import _args as A
from . import _transport
from ._errors import PptxArgError, PptxError
from ._script import Handle, Session, Value, drop_stale, unwrap
from .shape import Shape
from .slide import Slide, find_query, new_tag

_UNSET: Any = object()


class Deck:
    """一份演示文稿。读写操作写在 with deck: 块里，块结束时按顺序执行。"""

    def __init__(self, file_id: str | None = None, link_id: str | None = None, debug: bool = False) -> None:
        if (file_id is None) == (link_id is None):
            raise PptxArgError("file_id 与 link_id 必须且只能传一个")
        name, value = ("link_id", link_id) if file_id is None else ("file_id", file_id)
        if not isinstance(value, str) or not value.strip() or "://" in value:
            raise PptxArgError("请传入非空的 %s，而非完整文档链接" % name)
        drop_stale()
        self._s = Session({name: value.strip()}, debug=debug)

    def __enter__(self) -> "Deck":
        return self

    def __exit__(self, kind: Any, error: Any, tb: Any) -> None:
        if kind is None:
            self._s.commit()
        elif self._s.pending:
            print("[cowrite_pptx] 脚本出错，尚未提交的 %d 步操作没有发出" % self._s.discard())

    def commit(self) -> "Deck":
        """把攒下的操作合成一段脚本，一次请求发出。with 块结束时会自动调用。"""

        self._s.commit()
        return self

    @property
    def warnings(self) -> list[str]:
        """已提交的操作产生的提醒（越界、重叠、文本溢出等）。"""

        return list(self._s.warnings)

    @property
    def requests(self) -> int:
        """已发出的请求数。"""

        return self._s.requests

    # ---- 参数整理 ----
    @staticmethod
    def _pages(slides: Any, what: str) -> Any:
        """页选择：None / 'all' 表示全部；页码、Slide 或它们的列表。"""

        if slides is None or (isinstance(slides, str) and slides == "all"):
            return "all"
        items = list(slides) if isinstance(slides, (list, tuple)) else [slides]
        if not items:
            raise PptxArgError("%s 的页列表不能为空" % what)
        for it in items:
            if isinstance(it, Slide) or A.lazy(it):
                continue
            A.num(it, what + " 的页码", lo=1, integer=True)
        return items

    @staticmethod
    def _target(target: Any, what: str) -> Any:
        """作用范围：'all'、形状、页（Slide 或页码），或它们的列表。"""

        if isinstance(target, str):
            return A.choice(target, ("all",), what + " 的 target")
        items = list(target) if isinstance(target, (list, tuple)) else [target]
        if not items:
            raise PptxArgError("%s 的 target 不能为空" % what)
        for it in items:
            if not isinstance(it, Handle):
                A.num(it, what + " 的 target（页码）", lo=1, integer=True)
        return items

    # ---- 取页与读取 ----
    def slide(self, n: Any = None, *, id: Any = None, tag: str | None = None) -> Slide:
        """取页：deck.slide(3) 按页码（在这行执行时绑定到具体的页）、slide(id=页 id)、slide(tag='名称')。"""

        if isinstance(n, Slide):
            return n
        if sum(x is not None for x in (n, id, tag)) != 1:
            raise PptxArgError("deck.slide 需要且只需要一个定位方式：页码、id= 或 tag=")
        s = Slide(self._s, tag=tag)
        if n is not None:
            ref: Any = A.num(n, "页码", lo=1, integer=True)
        elif id is not None:
            ref = {"id": A.num(id, "页 id", integer=True)}
        else:
            if not isinstance(tag, str) or not tag:
                raise PptxArgError("tag 须为非空字符串")
            ref = {"tag": tag}
        self._s.declare(s, self._s.call("slide", ref), "deck.slide")
        return s

    def slides(self) -> list[Slide]:
        """全部页的句柄（需要云端结果，会提交）。"""

        out = []
        for it in self._s.get("slidesInfo()", "deck.slides").value:
            s = Slide(self._s)
            s._bound = [it["id"], it["index"]]
            out.append(s)
        return out

    def __len__(self) -> int:
        """页数（需要云端结果，会提交）。"""

        return int(self._s.get("pres.Slides.Count", "len(deck)").value)

    @property
    def size(self) -> Value:
        """页面尺寸 {w, h}，单位磅。"""

        return self._s.get("({ w: round(SLIDE_W()), h: round(SLIDE_H()) })", "deck.size")

    def layouts(self) -> Value:
        """版式列表 [{index, name}]。"""

        return self._s.get("layouts()", "deck.layouts")

    def fonts(self) -> Value:
        """全稿已使用的字体名列表 list[str]。"""

        return self._s.get("deckFonts()", "deck.fonts")

    def theme(self) -> Value:
        """文档与母版只读全景：{templateName, designs, masterName, masterBackground?, themeFonts?, themeColors?, headersFooters?}。"""

        return self._s.get("deckTheme()", "deck.theme")

    def outline(self, slides: Any = None, shapes: bool = True, text: bool = True, notes: bool = False, max_text: int = 300) -> Value:
        """整稿结构 {size, count, slides: [{index, id, layout, title, anim?, shapes?, notes?}]}。修改前先调用。"""

        o = {"slides": self._pages(slides, "outline"), "shapes": bool(shapes), "text": bool(text), "notes": bool(notes),
             "maxText": A.num(max_text, "max_text", lo=0, integer=True)}
        return self._s.get(self._s.call("outline", o), "deck.outline")

    def find(self, slide: Any = None, text: str | None = None, kind: str | None = None, placeholder: Any = None,
             name: str | None = None, max_text: int = 300) -> Value:
        """查找形状，返回信息列表（每项带 slide: {index, id}）。条件可组合：text（包含）、kind（类别）、placeholder（'title'/'body'）、name；slide 限定范围。"""

        q = find_query({"text": text, "kind": kind, "placeholder": placeholder, "name": name}, "deck.find")
        if slide is not None:
            q["slide"] = self._pages(slide, "deck.find")
        return self._s.get(self._s.call("findInfo", q, {"maxText": max_text}), "deck.find")

    def extract(self, slides: Any = None, notes: bool = True, tables: bool = True, format: str = "json") -> Value:
        """提取全文、表格和备注；format='md' 返回 Markdown 文本。"""

        o = {"slides": self._pages(slides, "extract"), "notes": bool(notes), "tables": bool(tables),
             "format": A.choice(format, ("json", "md"), "extract 的 format")}
        return self._s.get(self._s.call("extract", o), "deck.extract")

    def transitions(self, slides: Any = "all") -> Value:
        """各页的切换效果。"""

        return self._s.get(self._s.call("transition", self._pages(slides, "transitions")), "deck.transitions")

    def anim_list(self, slides: Any = "all") -> Value:
        """各页的动画，每页同 slide.anim.list()。"""

        return self._s.get(self._s.call("animList", self._pages(slides, "anim_list")), "deck.anim_list")

    # ---- 页 ----
    def add_slide(self, at: Any = "end", layout: Any = None) -> Slide:
        """新建页。at 为 1..页数+1 或 'end'；layout 为版式名称（deck.layouts()），省略为空白版式。"""

        s = Slide(self._s, tag=new_tag())
        expr = self._s.call("addSlide", A.position(at, "add_slide 的 at"), A.layout(layout))
        self._s.declare(s, self._s.call("tagged", A.Raw(expr), s._tag), "deck.add_slide", write=True)
        return s

    def delete(self, *slides: Any) -> None:
        """删除页（Slide 或页码）。"""

        if len(slides) == 1 and isinstance(slides[0], (list, tuple)):
            slides = tuple(slides[0])
        self._s.do(self._s.call("del", self._pages(list(slides), "delete")), "deck.delete")

    # ---- 批量文本与样式 ----
    def replace(self, find: str, to: str, target: Any = "all", match_case: bool = False) -> Value:
        """替换全部匹配项（含表格和组合内部），保留格式，返回 {count}。"""

        if not isinstance(find, str) or not find:
            raise PptxArgError("replace 的查找文本须为非空字符串")
        if not isinstance(to, str):
            raise PptxArgError("replace 的替换文本须为字符串，实际是 %r" % (to,))
        o = {"matchCase": A.flag(match_case, "replace 的 match_case")}
        return self._s.get(self._s.call("replace", self._target(target, "replace"), find, to, o), "deck.replace", write=True)

    def fill(self, mapping: Mapping[str, Any], target: Any = "all") -> Value:
        """把文本中的 {{key}} 换成值，返回每个 key 的替换次数。"""

        if not isinstance(mapping, Mapping) or not mapping:
            raise PptxArgError("fill 的第一个参数须为非空字典 {key: value}")
        data = {str(k): (v if A.lazy(v) else str(v)) for k, v in mapping.items()}
        return self._s.get(self._s.call("fill", self._target(target, "fill"), data), "deck.fill", write=True)

    def style(self, target: Any = "all", **style: Any) -> Value:
        """对范围内所有文本设置样式（参数同 shape.style），返回 {ranges}。"""

        st = A.style(style, "deck.style")
        if not st:
            raise PptxArgError("style 至少给出一项样式")
        return self._s.get(self._s.call("style", self._target(target, "style"), st), "deck.style", write=True)

    def replace_font(self, old: str, new: str) -> "Deck":
        """整稿把一种字体换成另一种。"""

        for v in (old, new):
            if not isinstance(v, str) or not v.strip():
                raise PptxArgError("replace_font 的字体名须为非空字符串")
        self._s.do(self._s.call("replaceFont", old, new), "deck.replace_font")
        return self

    def replace_color(
        self,
        old: str,
        new: str,
        target: Any = "all",
        scope: str | Sequence[str] = "all",
    ) -> Value:
        """按精确色值批量替换配色，返回 {count}。scope 为 'all' 或 'fill'/'text'/'line'/'background'（或其列表）。"""

        c_old = A.color(old, "replace_color 的 old")
        c_new = A.color(new, "replace_color 的 new")
        if scope == "all":
            sc: Any = "all"
        else:
            items = [scope] if isinstance(scope, str) else list(scope)
            if not items:
                raise PptxArgError("replace_color 的 scope 不能为空")
            sc = [A.choice(x, A.COLOR_SCOPES, "replace_color 的 scope") for x in items]
        return self._s.get(self._s.call("replaceColor", self._target(target, "replace_color"), c_old, c_new, sc), "deck.replace_color", write=True)

    def set_background(
        self,
        color: Any = _UNSET,
        *,
        slides: Any = "all",
        gradient: Any = None,
        picture: str | None = None,
        follow_master: bool | None = None,
        master: bool = False,
    ) -> "Deck":
        """批量设置多页、全稿或母版背景（精准纯色、双色渐变、图片或恢复跟随母版）。master=True 时直接修改幻灯片母版背景。"""

        if master:
            if follow_master is not None:
                raise PptxArgError("设置母版背景时不能传 follow_master")
            spec = A.fill_spec(
                color, _UNSET,
                gradient=gradient, picture=picture,
                allow_none=False, upload_picture=_transport.image_url, what="deck.set_background",
            )
            self._s.do(self._s.call("setMasterBg", spec), "deck.set_background")
            return self
        spec = A.fill_spec(
            color, _UNSET,
            gradient=gradient, picture=picture, follow_master=follow_master,
            allow_none=False, upload_picture=_transport.image_url, what="deck.set_background",
        )
        self._s.do(self._s.call("setSlideBg", self._pages(slides, "set_background"), spec), "deck.set_background")
        return self

    # ---- 排版 ----
    def align(self, shapes: Sequence[Shape], direction: str, to_slide: bool = False, group: bool = True) -> "Deck":
        """对齐：left/center/right/top/middle/bottom。默认以这组形状的外框为基准，to_slide=True 以页面为基准。"""

        A.choice(direction, ("left", "center", "right", "top", "middle", "bottom"), "align 的方向")
        o: dict[str, Any] = {"group": A.flag(group, "align 的 group")}
        if to_slide:
            o["to"] = "slide"
        self._s.do(self._s.call("align", A.shapes(shapes, "align"), direction, o), "deck.align")
        return self

    def distribute(self, shapes: Sequence[Shape], axis: str, to_slide: bool = False, gap: float | None = None,
                   group: bool = True) -> "Deck":
        """等距分布：'h' 或 'v'。默认在首尾形状之间分布；to_slide=True 在整页范围内；gap 指定固定间距。"""

        A.choice(axis, ("h", "v"), "distribute 的方向")
        items = A.shapes(shapes, "distribute")
        if len(items) < 2:
            raise PptxArgError("distribute 至少需要 2 个形状")
        o: dict[str, Any] = {"group": A.flag(group, "distribute 的 group")}
        if to_slide:
            o["to"] = "slide"
        if gap is not None:
            o["gap"] = A.num(gap, "distribute 的 gap", lo=0)
        self._s.do(self._s.call("distribute", items, axis, o), "deck.distribute")
        return self

    def uniform(self, shapes: Sequence[Shape], w: float | None = None, h: float | None = None, fit: str | None = None) -> "Deck":
        """统一尺寸（默认取第 1 个形状的尺寸），保持比例并以原中心对齐；fit='stretch' 拉伸。"""

        o: dict[str, Any] = {}
        if w is not None:
            o["w"] = A.num(w, "uniform 的 w", lo=1)
        if h is not None:
            o["h"] = A.num(h, "uniform 的 h", lo=1)
        if fit is not None:
            o["fit"] = A.choice(fit, ("contain", "stretch"), "uniform 的 fit")
        self._s.do(self._s.call("uniform", A.shapes(shapes, "uniform"), o), "deck.uniform")
        return self

    def grid(self, rows: int, cols: int, area: Any = None, margin: float | None = None, gap: float | None = None,
             top: float | None = None, bottom: float | None = None) -> Value:
        """划分成 rows×cols 个等大区域，返回 box 列表（行优先）。传 area 在该区域内划分，否则在整页内按边距划分。"""

        rows, cols = A.num(rows, "grid 的 rows", lo=1, integer=True), A.num(cols, "grid 的 cols", lo=1, integer=True)
        o: dict[str, Any] = {}
        if area is not None:
            o["area"] = A.box(area, "grid 的 area")
        for k, v in (("margin", margin), ("gap", gap), ("top", top), ("bottom", bottom)):
            if v is not None:
                o[k] = A.num(v, "grid 的 " + k, lo=0)
        return self._s.get(self._s.call("grid", rows, cols, o), "deck.grid", n=int(rows) * int(cols))

    def divide(self, box: Any, direction: str, parts: Any, gap: float = 16) -> Value:
        """把一个区域切成几块，返回 box 列表。'h' 得到左右各栏，'v' 得到上下各行。
        parts：份数（3）、权重（[2, 1]），可混入固定尺寸（[1, '84pt'] 或 [1, {'pt': 读取到的数值}]）。"""

        A.choice(direction, ("h", "v"), "divide 的方向")
        if isinstance(parts, (list, tuple)):
            if not parts:
                raise PptxArgError("divide 至少要 1 份")
            for p in parts:
                if isinstance(p, str):
                    if not re.match(r"^\d+(\.\d+)?\s*pt$", p):
                        raise PptxArgError("divide 的固定尺寸写作 '84pt' 或 {'pt': 84}，实际是 %r" % p)
                elif isinstance(p, Mapping):
                    if set(p) != {"pt"}:
                        raise PptxArgError("divide 的固定尺寸写作 '84pt' 或 {'pt': 84}，实际是 %r" % (p,))
                    A.num(p["pt"], "divide 的固定尺寸", lo=0)
                else:
                    A.num(p, "divide 的权重", lo=0.0001)
            n, parts = len(parts), list(parts)
        else:
            n = int(A.num(parts, "divide 的份数", lo=1, integer=True))
        return self._s.get(self._s.call("divide", A.box(box, "divide 的 box"), direction, parts, A.num(gap, "divide 的 gap", lo=0)),
                           "deck.divide", n=n)

    def verify(self, slides: Any = "all", all: bool = False) -> Value:
        """检查越界、重叠、文本溢出，返回 {ok, issues}。默认只看本组操作改动过的形状，all=True 检查全部。"""

        return self._s.get(self._s.call("verify", self._pages(slides, "verify"), {"all": bool(all)}), "deck.verify")

    def audit(self, slides: Any = "all", mode: str | None = None, brief: bool = False, min_size: float | None = None) -> Value:
        """排版诊断。mode：'show'（默认，按放映逐帧判断）或 'static'（打印、导出等静态画面）；brief=True 只给有问题的页的汇总。"""

        o: dict[str, Any] = {"brief": bool(brief)}
        if mode is not None:
            o["mode"] = A.choice(mode, ("show", "static"), "audit 的 mode")
        if min_size is not None:
            o["minSize"] = A.num(min_size, "audit 的 min_size", lo=1)
        return self._s.get(self._s.call("audit", self._pages(slides, "audit"), o), "deck.audit")

    # ---- 导出、截图、落盘（引擎外动作：先提交并保存，再执行） ----
    def _page_numbers(self, pages: Any) -> list[int] | None:
        if pages is None or pages == "all":
            self._s.get("pres.Slides.Count", "deck.export").value
            return None
        if isinstance(pages, str):
            out: list[int] = []
            for part in pages.split(","):
                m = re.match(r"^\s*(\d+)\s*(?:-\s*(\d+))?\s*$", part)
                if not m:
                    raise PptxArgError('pages 格式应为 "1-3,5"，实际是 %r' % pages)
                a, b = int(m.group(1)), int(m.group(2) or m.group(1))
                out.extend(range(a, b + 1))
            self._s.get("pres.Slides.Count", "deck.export").value
        else:
            out = [int(p) for p in self._s.get(self._s.call("pagesOf", self._pages(pages, "export 的 pages")), "deck.export").value]
        count = self._s.count or 0
        for p in out:
            if p < 1 or p > count:
                raise PptxArgError("页码越界：%d（共 %d 页）" % (p, count))
        return sorted(set(out))

    def export(self, format: str = "pdf", pages: Any = None, dpi: int | None = None, to: str | None = None) -> dict[str, Any]:
        """导出到本地：'pdf'、'png'（逐页图片）、'long'（长图，仅连续页）。pages 如 '1-3,5'、[1, 3]；dpi 为 96/150/300。
        会先提交此前的修改。返回 {path 或 dir/files, ...}。"""

        fmt = A.choice(str(format).lower(), ("pdf", "png", "long"), "export 的 format")
        if dpi is not None:
            A.choice(dpi, (96, 150, 300), "export 的 dpi")
        nums = self._page_numbers(pages)
        return _transport.export(self._s.identity, self._s.title, self._s.count or 0, fmt, nums, dpi or 150, to)

    def snapshot(self, slides: Any = "all", frames: Any = False) -> dict[str, Any]:
        """把指定页渲染成 PNG 供读图自检，返回 {files, pages}。frames=True 时有动画的页按放映每一步各截一张
        （返回 {files, frames: [{page, frame, file}]}），也可写 frames=[0, 3]。会先提交此前的修改。"""

        sel = self._pages(slides, "snapshot")
        if not frames:
            pages = self._s.get(self._s.call("pagesOf", sel), "deck.snapshot").value
            shots = _transport.snapshot(self._s.identity, [{"at": p, "page": p, "frame": None} for p in pages], self._s.count)
            out = {"pages": pages, "files": [x["file"] for x in shots]}
            if shots and shots[0].get("warning"):
                out["warning"] = shots[0]["warning"]
            return out
        if frames is not True:
            frames = [A.num(k, "snapshot 的帧号", lo=0, integer=True) for k in (frames if isinstance(frames, (list, tuple)) else [frames])]
        token = "lx-frame-" + uuid.uuid4().hex[:12]
        try:
            made = self._s.get(self._s.call("frameSlides", sel, frames, token), "deck.snapshot", write=True).value
            shots = _transport.snapshot(self._s.identity, made["items"], self._s.count)
        finally:
            try:
                self._s.do(self._s.call("dropTagged", token), "清理分帧截图的临时页")
                self._s.commit()
            except PptxError as error:
                print("[cowrite_pptx] 提醒：分帧截图的临时页清理失败（%s）；请手动删除文末的临时页，或再做一次分帧截图" % error.message)
        out = {"frames": shots, "files": [x["file"] for x in shots]}
        if shots and shots[0].get("warning"):
            out["warning"] = shots[0]["warning"]
        return out

    def save_text(self, content: Any, path: str) -> dict[str, Any]:
        """把字符串或读取结果写到本地文件，适合讲稿、提取结果这类大文本。"""

        return _transport.save_text(unwrap(content), path)
