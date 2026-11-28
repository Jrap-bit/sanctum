"""Generate source-derived DSMs. Run: python3 scripts/generate_dsm.py.

Requires Node and the frontend's installed TypeScript; uses Python's standard library.
Rows depend on columns. Counts represent distinct directed file pairs, not symbols.
"""
import ast
import csv
import hashlib
import html
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output" / "dependency-structure-matrix"
GROUPS = [
    "FE pages & layouts", "FE components", "FE state & hooks", "FE HTTP client",
    "FE WebSocket client", "FE type contracts", "FE demo API & data", "FE styles",
    "BE entrypoints & CLI", "BE access routes", "BE clinical routes",
    "BE document routes", "BE insight routes", "BE governance routes",
    "BE shared API", "BE services", "BE workers", "BE domain rules",
    "BE adapters", "BE core", "BE database models",
]


def group(path):
    if path.startswith("frontend/"):
        if path.endswith(".css"):
            return 7
        if "/demo-api/" in path or path.endswith("/demo.ts"):
            return 6
        for name, index in [("api.ts", 3), ("ws.ts", 4), ("types.ts", 5)]:
            if path.endswith("/lib/" + name):
                return index
        return 0 if "/src/app/" in path else 1 if "/components/" in path else 2
    for name, index in [("access", 9), ("clinical", 10), ("documents", 11),
                        ("insights", 12), ("governance", 13)]:
        if "/api/" + name + "/" in path:
            return index
    for name, index in [("api", 14), ("services", 15), ("workers", 16),
                        ("domain", 17), ("adapters", 18), ("core", 19), ("db", 20)]:
        if "/app/" + name + "/" in path:
            return index
    return 8


TS_SCAN = r"""
const fs = require('fs'), path = require('path');
const root = process.cwd();
const ts = require(path.join(root, 'frontend/node_modules/typescript'));
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const cfgPath = path.join(root, 'frontend/tsconfig.json');
const cfg = ts.readConfigFile(cfgPath, ts.sys.readFile);
if (cfg.error) throw new Error(ts.flattenDiagnosticMessageText(cfg.error.messageText, '\n'));
const options = ts.parseJsonConfigFileContent(cfg.config, ts.sys, path.dirname(cfgPath)).options;
const rows = [];
for (const file of input) {
  const absolute = path.join(root, file), content = fs.readFileSync(absolute, 'utf8');
  const tree = ts.createSourceFile(absolute, content, ts.ScriptTarget.Latest, true);
  if (tree.parseDiagnostics.length) throw new Error('Parse error in ' + file);
  function emit(spec, kind, node) {
    const line = tree.getLineAndCharacterOfPosition(node.getStart(tree)).line + 1;
    const local = spec.startsWith('.') || spec.startsWith('@/');
    let target = ts.resolveModuleName(spec, absolute, options, ts.sys).resolvedModule?.resolvedFileName;
    if (local && !target) {
      const base = spec.startsWith('@/') ? path.join(root, 'frontend/src', spec.slice(2)) : path.resolve(path.dirname(absolute), spec);
      if (fs.existsSync(base) && fs.statSync(base).isFile()) target = base;
    }
    rows.push({source:file, target:local && target ? path.relative(root,target).split(path.sep).join('/') : spec,
      kind, line, specifier:spec, local, unresolved:local && !target});
  }
  function visit(n) {
    if (ts.isImportDeclaration(n) || ts.isExportDeclaration(n)) {
      if (n.moduleSpecifier && ts.isStringLiteral(n.moduleSpecifier)) {
        const clause=n.importClause, bindings=clause?.namedBindings;
        const typeOnly=!!n.isTypeOnly || !!clause?.isTypeOnly ||
          (!clause?.name && bindings && ts.isNamedImports(bindings) && bindings.elements.length>0 && bindings.elements.every(e=>e.isTypeOnly));
        emit(n.moduleSpecifier.text, typeOnly ? 'type-only' : 'import', n);
      }
    } else if (ts.isImportEqualsDeclaration(n) && ts.isExternalModuleReference(n.moduleReference) && n.moduleReference.expression) {
      emit(n.moduleReference.expression.text, n.isTypeOnly ? 'type-only' : 'import', n);
    } else if (ts.isImportTypeNode(n) && ts.isLiteralTypeNode(n.argument) && ts.isStringLiteral(n.argument.literal)) {
      emit(n.argument.literal.text, 'type-only', n);
    } else if (ts.isCallExpression(n) && n.arguments.length && ts.isStringLiteral(n.arguments[0]) &&
        (n.expression.kind===ts.SyntaxKind.ImportKeyword || (ts.isIdentifier(n.expression) && n.expression.text==='require'))) {
      emit(n.arguments[0].text, n.expression.kind===ts.SyntaxKind.ImportKeyword ? 'dynamic-import' : 'import', n);
    }
    ts.forEachChild(n, visit);
  }
  visit(tree);
}
process.stdout.write(JSON.stringify(rows));
"""


def scan(files):
    modules = {}
    for path in files:
        if path.endswith(".py"):
            parts = Path(path).relative_to("backend").with_suffix("").parts
            modules[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    edges, external, unresolved = [], [], []

    def add(source, target, kind, line, specifier, local=True):
        row = dict(source=source, target=target, kind=kind, line=line, specifier=specifier)
        if not local:
            external.append(row)
        elif target not in files:
            unresolved.append(row)
        elif source != target:
            edges.append(row)

    for path in files:
        if not path.endswith(".py"):
            continue
        tree = ast.parse((ROOT / path).read_text(), filename=path)
        package = list(Path(path).relative_to("backend").parts[:-1])
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    add(path, modules.get(alias.name, alias.name), "import", node.lineno,
                        alias.name, alias.name == "app" or alias.name.startswith("app."))
            elif isinstance(node, ast.ImportFrom):
                base = ".".join(package[:len(package) - node.level + 1]) if node.level else ""
                base = ".".join(filter(None, [base, node.module]))
                for alias in node.names:
                    child = base + "." + alias.name
                    target = child if child in modules else base
                    add(path, modules.get(target, target), "import", node.lineno,
                        "." * node.level + (node.module or "") + " import " + alias.name,
                        base == "app" or base.startswith("app."))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if path.endswith("/adapters/registry.py") and re.fullmatch(r"app\.[\w.]+:\w+", node.value):
                    target = node.value.split(":")[0]
                    add(path, modules.get(target, target), "registry-option", node.lineno, node.value)
            elif isinstance(node, ast.List):
                for first, second in zip(node.elts, node.elts[1:]):
                    if isinstance(first, ast.Constant) and first.value == "-m" and isinstance(second, ast.Constant):
                        target = second.value
                        if isinstance(target, str) and target.startswith("app."):
                            add(path, modules.get(target, target), "subprocess", second.lineno, target)
    ts_files = [p for p in files if p.endswith((".ts", ".tsx"))]
    result = subprocess.run(["node", "-e", TS_SCAN], cwd=ROOT, input=json.dumps(ts_files),
                            text=True, capture_output=True, check=True)
    for row in json.loads(result.stdout):
        add(row["source"], row["target"], row["kind"], row["line"], row["specifier"], row["local"])
    # CSS dependencies are included without treating selectors as module dependencies.
    for path in files:
        if path.endswith(".css"):
            content = (ROOT / path).read_text()
            for match in re.finditer(r'@import\s+(?:url\()?\s*[\'\"]([^\'\"]+)', content):
                spec = match[1]
                target = (ROOT / path).parent / spec
                local = not re.match(r"https?:|//", spec)
                add(path, target.resolve().relative_to(ROOT).as_posix() if local else spec,
                    "import", content[:match.start()].count("\n") + 1, spec, bool(local))
    def unique(rows):
        return sorted({tuple(r.values()): r for r in rows}.values(), key=lambda r: (r["source"], r["target"], r["kind"], r["line"]))
    return unique(edges), unique(external), unique(unresolved)


def cycles(files, edges):
    graph = {p: set() for p in files}
    for edge in edges:
        graph[edge["source"]].add(edge["target"])
    visited, order = set(), []
    def visit(node):
        if node in visited:
            return
        visited.add(node)
        for other in sorted(graph[node]):
            visit(other)
        order.append(node)
    for node in files:
        visit(node)
    reverse = {p: set() for p in files}
    for source, targets in graph.items():
        for target in targets:
            reverse[target].add(source)
    visited.clear()
    def collect(node, component):
        if node in visited:
            return
        visited.add(node)
        component.append(node)
        for other in sorted(reverse[node]):
            collect(other, component)
    result = []
    for node in reversed(order):
        component = []
        collect(node, component)
        if len(component) > 1:
            result.append(sorted(component))
    return sorted(result)


def csv_write(name, rows):
    with (OUT / name).open("w", newline="") as file:
        csv.writer(file).writerows(rows)


def matrix_csv(name, labels, pairs):
    csv_write(name, [["Row depends on column", *labels]] + [
        [source, *[pairs[source, target] for target in labels]] for source in labels])


def evidence_line(path, needle):
    return next(n for n, line in enumerate((ROOT / path).read_text().splitlines(), 1) if needle in line)


def main():
    files = sorted(p.relative_to(ROOT).as_posix() for folder in ["frontend/src", "backend/app"]
                   for p in (ROOT / folder).rglob("*") if p.suffix in {".py", ".ts", ".tsx", ".css"})
    edges, external, unresolved = scan(files)
    if unresolved:
        raise SystemExit("Unresolved local dependencies: " + json.dumps(unresolved, indent=2))
    pairs = {(e["source"], e["target"]) for e in edges}
    import_edges = [e for e in edges if e["kind"] == "import"]
    group_pairs = Counter((GROUPS[group(s)], GROUPS[group(t)]) for s, t in pairs)
    incoming = Counter(t for s, t in pairs)
    outgoing = Counter(s for s, t in pairs)
    nodes = [dict(path=p, group=group(p), fanIn=incoming[p], fanOut=outgoing[p],
                  sha256=hashlib.sha256((ROOT / p).read_bytes()).hexdigest()) for p in files]
    runtime = [
        dict(source="frontend/src/lib/api.ts", target="backend/app/main.py", kind="HTTP (production)",
             evidence=["frontend/src/lib/api.ts:" + str(evidence_line("frontend/src/lib/api.ts", "export const API_BASE")),
                       "frontend/next.config.ts:" + str(evidence_line("frontend/next.config.ts", "destination:")),
                       "Caddyfile:" + str(evidence_line("Caddyfile", "reverse_proxy api"))]),
        dict(source="frontend/src/lib/api.ts", target="frontend/src/app/demo-api/v1/[...path]/route.ts", kind="HTTP (demo only)",
             evidence=["frontend/src/lib/api.ts:" + str(evidence_line("frontend/src/lib/api.ts", "export const API_BASE")),
                       "frontend/src/app/demo-api/v1/[...path]/route.ts:1"]),
        dict(source="frontend/src/lib/ws.ts", target="backend/app/api/ws.py", kind="WebSocket (production)",
             evidence=["frontend/src/lib/ws.ts:" + str(evidence_line("frontend/src/lib/ws.ts", "/api/v1/ws/jobs/")),
                       "backend/app/api/ws.py:" + str(evidence_line("backend/app/api/ws.py", "@router.websocket"))]),
    ]
    data = dict(generatedAt=datetime.now(timezone.utc).isoformat(),
                gitHead=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                scope=["frontend/src", "backend/app"], groups=GROUPS, nodes=nodes,
                edges=edges, externalImports=external, runtimeLinks=runtime,
                cyclesImports=cycles(files, import_edges), cyclesAll=cycles(files, edges),
                unresolved=unresolved, uniqueFilePairs=len(pairs))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "dependencies.json").write_text(json.dumps(data, indent=2) + "\n")
    matrix_csv("subsystems.csv", GROUPS, group_pairs)
    binary = Counter({pair: 1 for pair in pairs})
    matrix_csv("files.csv", files, binary)
    matrix_csv("frontend.csv", [p for p in files if p.startswith("frontend/")], binary)
    matrix_csv("backend.csv", [p for p in files if p.startswith("backend/")], binary)
    csv_write("edges.csv", [["source", "target", "kind", "line", "specifier"]] + [list(e.values()) for e in edges])
    csv_write("modules.csv", [["file", "subsystem", "fan_in", "fan_out", "sha256"]] + [
        [n["path"], GROUPS[n["group"]], n["fanIn"], n["fanOut"], n["sha256"]] for n in nodes])
    template = (ROOT / "scripts" / "dsm-template.html").read_text()
    encoded = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    (OUT / "matrix.html").write_text(template.replace("__DSM_DATA__", encoded))
    overview = dict(groups=GROUPS, files=len(files), pairs=len(pairs),
                    cells=[[group_pairs[a, b] for b in GROUPS] for a in GROUPS])
    (OUT / "overview.html").write_text((ROOT / "scripts" / "dsm-overview.html").read_text().replace(
        "__DSM_DATA__", json.dumps(overview, separators=(",", ":"))))
    # A compact, scalable figure suitable for a report, independent of JavaScript.
    size, left, top = 30, 255, 115
    width, height = left + size * len(GROUPS) + 30, top + size * len(GROUPS) + 70
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">',
           '<title>Sanctum Dependency Structure Matrix</title>',
           '<desc>Rows depend on columns. Cells count distinct directed file pairs. Diagonal cells count dependencies within a subsystem.</desc>',
           f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
           '<g font-family="Arial, sans-serif" fill="#17283a">',
           '<text x="18" y="28" font-size="22">Sanctum · Dependency Structure Matrix</text>',
           '<text x="18" y="52" font-size="13">Rows depend on columns · distinct file pairs · imports + type links + conditional adapters + subprocess</text>',
           f'<text x="18" y="73" font-size="12">HEAD {data["gitHead"][:8]} · {len(files)} source files · {len(pairs)} directed pairs · runtime HTTP/WS excluded</text>']
    maximum = max(group_pairs.values())
    for i, name in enumerate(GROUPS):
        svg += [f'<text x="{left-10}" y="{top+i*size+20}" text-anchor="end" font-size="13">{i+1:02d} {html.escape(name)}</text>',
                f'<text x="{left+i*size+15}" y="{top-10}" text-anchor="middle" font-size="12">{i+1:02d}</text>']
        for j, target in enumerate(GROUPS):
            count = group_pairs[name, target]
            x, y = left + j * size, top + i * size
            opacity = .13 + .55 * count / maximum if count else 0
            fill = "#64748b" if i == j else "#087e8b"
            svg.append(f'<rect x="{x}" y="{y}" width="29" height="29" fill="{fill}" fill-opacity="{opacity:.3f}"><title>{html.escape(name)} → {html.escape(target)}: {count}</title></rect>')
            if count:
                svg.append(f'<text x="{x+15}" y="{y+20}" text-anchor="middle" font-size="12">{count}</text>')
    svg += [f'<text x="18" y="{height-30}" font-size="12">Teal = between subsystems · Gray diagonal = within subsystem · Blank = no detected dependency</text>', '</g></svg>']
    (OUT / "subsystems.svg").write_text("\n".join(svg))
    print(json.dumps({"output": str(OUT), "files": len(files), "frontend": sum(p.startswith("frontend/") for p in files),
                      "backend": sum(p.startswith("backend/") for p in files), "pairs": len(pairs),
                      "kinds": dict(Counter(e["kind"] for e in edges)), "cyclesImports": data["cyclesImports"],
                      "cyclesAll": data["cyclesAll"], "mostDependedOn": sorted(nodes, key=lambda n: -n["fanIn"])[:6]}, indent=2))


if __name__ == "__main__":
    main()
