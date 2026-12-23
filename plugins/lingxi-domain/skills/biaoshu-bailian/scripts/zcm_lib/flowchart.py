"""Offline SVG for the platform's Mermaid flowcharts. Never evaluate directives or HTML."""
from html import escape
import re
import unicodedata

_NODE = re.compile(r'([\w]+)\s*(\[[^\]]*\]|\([^)]*\)|\{[^}]*\})?')
_LINK = re.compile(r'\s*(-->|==>|-\.->|---)\s*(?:\|([^|]*)\|\s*)?')
_ROW = re.compile(r'subgraph\s+(r\d+)(?:\[\s*"\s*"\s*\])?')
_HEADER = re.compile(r'(?:flowchart|graph)\s+(TB|TD|BT|LR|RL)', re.I)


def _parse(source):
    if len(source) > 12000:
        raise ValueError
    source = re.sub(r"^((?:flowchart|graph)\s+(?:TB|TD|LR|RL|BT))\s*;[ \t]*", r"\1\n", source.strip(), flags=re.I)
    lines = [s.strip() for s in source.strip().rstrip(';').splitlines()
             if s.strip() and not s.strip().startswith('%%')]
    heading = _HEADER.fullmatch(lines.pop(0).rstrip(';'))
    if not heading:
        raise ValueError
    direction = heading[1].upper()
    nodes, edges, rows, joins = {}, {}, {}, set()
    group = None
    for line in lines:
        line = line.rstrip(';').strip()
        if re.match(r'^(?:classDef|class|style|linkStyle|click)\s', line):
            continue  # ignore all custom styling and interactions
        start = _ROW.fullmatch(line)
        if start and group is None and start[1] not in rows:
            group = start[1]
            rows[group] = ['LR', []]
            continue
        if group and line in ('direction LR', 'direction RL'):
            rows[group][0] = line[-2:]
            continue
        if group and line == 'end':
            group = None
            continue
        join = re.fullmatch(r'(r\d+)\s*-->\s*(r\d+)', line)
        if rows and not group and join:
            joins.add(join.groups())  # older servers repeat joins after every row
            continue
        pos, previous = 0, None
        while pos < len(line):
            node = _NODE.match(line, pos)
            if not node:
                raise ValueError
            key, shape = node.groups()
            if shape:
                nodes[key] = (shape[0], shape[1:-1].strip().strip('"'))
            else:
                nodes.setdefault(key, ('[', key))
            if group and key not in rows[group][1]:
                rows[group][1].append(key)
            if previous is not None:
                edges[previous, key] = link
            pos = node.end()
            if pos == len(line):
                break
            if line[pos] == ';':
                pos += 1
                while pos < len(line) and line[pos].isspace():
                    pos += 1
                previous = None
                continue
            arrow = _LINK.match(line, pos)
            if not arrow or arrow.end() == len(line):
                raise ValueError
            previous, link, pos = key, arrow.groups(), arrow.end()
    if not nodes or len(nodes) > 80 or len(edges) > 120 or group:
        raise ValueError
    if rows:
        order = list(rows)
        layout = [k for _, layer in rows.values() for k in layer]
        if (any(not layer for _, layer in rows.values()) or len(layout) != len(nodes)
                or set(layout) != set(nodes) or not set(zip(order, order[1:])) <= joins):
            raise ValueError
        for a, b in sorted(joins):
            edges[rows[a][1][-1], rows[b][1][0]] = ('-->', None)
        return nodes, edges, [layer[::-1] if d == 'RL' else layer for d, layer in rows.values()], False

    # Stable topological layers. Break cycles in declaration order, keeping return arrows.
    parents = {k: set() for k in nodes}
    for a, b in edges:
        parents[b].add(a)
    layers = []
    while parents:
        layer = [k for k, incoming in parents.items() if not incoming] or [next(iter(parents))]
        layers.append(layer)
        for key in layer:
            del parents[key]
        for incoming in parents.values():
            incoming.difference_update(layer)
    if direction in ('BT', 'RL'):
        layers.reverse()
    return nodes, edges, layers, direction in ('LR', 'RL')


def _wrap(text):
    widths = [2 if unicodedata.east_asian_width(c) in 'FWA' else 1 for c in text]
    total = sum(widths)
    limit = min(14, (total + 1)//2 + 1) if 14 < total <= 28 else 14
    lines, line, width = [], '', 0
    for c, size in zip(text, widths):
        if width + size > limit:
            lines.append(line)
            line, width = '', 0
        line += c
        width += size
    return lines + [line]


def _svg(nodes, edges, layers, horizontal):
    labels = {k: _wrap(text) for k, (_, text) in nodes.items()}
    w = 128
    h = 24 + 20 * max(map(len, labels.values()))
    longest = max(map(len, layers))
    cols, rows = (len(layers), longest) if horizontal else (longest, len(layers))
    dx = w + (86 if any(label for _, label in edges.values()) else 36)
    dy = h + 46
    width, height = cols * dx, rows * dy
    points = {}
    for i, layer in enumerate(layers):
        for j, key in enumerate(layer):
            u, v = i + .5, j + (longest-len(layer)+1)/2
            x, y = (u, v) if horizontal else (v, u)
            points[key] = (round(x*dx), round(y*dy))
    out = [f'<div class="wide diagram"><svg xmlns="http://www.w3.org/2000/svg" role="img" '
           f'aria-label="流程图" viewBox="0 0 {width} {height}" width="{width}" '
           f'style="min-width:{int(width*.76)}px;max-width:100%">']
    for (a, b), (arrow, label) in edges.items():
        x, y = points[a]
        X, Y = points[b]
        if x == X and y == Y:
            raise ValueError
        vx, vy = (1 if X>x else -1), (1 if Y>y else -1)
        across = y == Y or (horizontal and x != X)
        if x == X and abs(Y-y) > dy:
            # Route the closing edge of a cycle outside intermediate rows.
            side = 1 if x >= width/2 else -1
            x = X = x + side*w//2
            route = f'H{x+side*13}V{Y}'
            tip = f'm{7*side},-4 l{-7*side},4 l{7*side},4'
        elif y == Y and abs(X-x) > dx:
            y = Y = y - h//2
            route = f'V{y-14}H{X}'
            tip = 'm-4,-7 l4,7 l4,-7'
        elif across:
            x, X = x+vx*w//2, X-vx*w//2
            route = f'H{(x+X)//2}V{Y}'
            tip = f'm{-7*vx},-4 l{7*vx},4 l{-7*vx},4'
        elif abs(Y-y)>dy:
            gutter = width-6 if x > width/2 else 6
            y, Y = y+vy*h//2, Y-vy*h//2
            route = f'V{y+vy*14}H{gutter}V{Y-vy*14}H{X}'
            tip = f'm-4,{-7*vy} l4,{7*vy} l4,{-7*vy}'
        else:
            y, Y = y+vy*h//2, Y-vy*h//2
            route = f'V{(y+Y)//2}H{X}'
            tip = f'm-4,{-7*vy} l4,{7*vy} l4,{-7*vy}'
        dash = ' stroke-dasharray="5 4"' if arrow == '-.->' else ''
        stroke = 3 if arrow == '==>' else 1.7
        out.append(f'<path d="M{x},{y}{route}L{X},{Y}" fill="none" stroke="#5275af" stroke-width="{stroke}"{dash}/>')
        if arrow != '---':
            out.append(f'<path d="M{X},{Y}{tip}Z" fill="#5275af"/>')
        if label:
            out.append(f'<text x="{(x+X)//2}" y="{(y+Y)//2-4}" text-anchor="middle" stroke="white" '
                       f'stroke-width="4" paint-order="stroke" fill="#38527c" font-size="12">{escape(label)}</text>')
    # Preserve reading order for assistive technology, independent of layout.
    for key in nodes:
        x, y = points[key]
        shape = nodes[key][0]
        out.append(f'<g transform="translate({x} {y})" fill="#edf3ff" stroke="#85a8ea">')
        if shape == '{':
            out.append(f'<path d="M{-w//2},0 l14,{-h//2} h{w-28} l14,{h//2} l-14,{h//2} h{28-w}Z"/>')
        else:
            radius = h//2 if shape == '(' else 7
            out.append(f'<rect x="{-w//2}" y="{-h//2}" width="{w}" height="{h}" rx="{radius}"/>')
        for j, line in enumerate(labels[key]):
            offset = 5 + (j-(len(labels[key])-1)/2)*19
            out.append(f'<text text-anchor="middle" y="{offset}" stroke="none" fill="#193b76" '
                       f'font-size="14">{escape(line)}</text>')
        out.append('</g>')
    return ''.join(out) + '</svg></div>'


def flowchart(source):
    try:
        return _svg(*_parse(source))
    except (ValueError, IndexError, KeyError):
        return ('<details class="source"><summary>此流程图暂无法预览，查看源文</summary><pre>'
                + escape(source) + '</pre></details>')
