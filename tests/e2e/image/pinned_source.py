"""The copy of upstream's tool_result_with_citations in tests/image/test_tool_result_flow.py must equal the function of
the built image, verbatim: the citation hooks are tested against that copy, so an upgrade that changes the function
must fail here and not slip through.

    python tests/e2e/image/pinned_source.py <container>      # e.g. owui-seeder-owui-1 (image-e2e.yml) or owui-image-owui-1
"""

import ast
import subprocess
import sys
from pathlib import Path

container = sys.argv[1]
tree = ast.parse((Path(__file__).resolve().parents[2] / "image" / "test_tool_result_flow.py").read_text())
copy = next(
    ast.literal_eval(n.value)
    for n in tree.body
    if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "TOOL_RESULT_WITH_CITATIONS" for t in n.targets)
)
code = (
    "import inspect, sys\n"
    "import open_webui.utils.middleware as m\n"
    "sys.stderr.write('SOURCE-BEGIN\\n' + inspect.getsource(m.tool_result_with_citations) + '\\nSOURCE-END\\n')\n"
)
out = subprocess.run(
    ["docker", "exec", "-i", "-w", "/app/backend", container, "python3", "-"],
    input=code,
    capture_output=True,
    text=True,
).stderr
upstream = out.split("SOURCE-BEGIN\n", 1)[-1].split("\nSOURCE-END", 1)[0] if "SOURCE-BEGIN" in out else ""
if not upstream or upstream.strip() != copy.strip():
    print(
        "FAIL tool_result_with_citations differs from the copy in tests/image/test_tool_result_flow.py (or was not found)"
    )
    print(upstream or out[-500:])
    sys.exit(1)
print("ok   tool_result_with_citations equals the copy in tests/image/test_tool_result_flow.py")

# DoclingLoader.load: docling_limits.py wraps it without copying, and its tests run on this copy.
tree = ast.parse((Path(__file__).resolve().parents[2] / "image" / "test_docling_limits.py").read_text())
copy = next(
    ast.literal_eval(n.value)
    for n in tree.body
    if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "DOCLING_LOAD" for t in n.targets)
)
code = (
    "import inspect, sys, textwrap\n"
    "import open_webui.retrieval.loaders.main as m\n"
    "sys.stderr.write('SOURCE-BEGIN\\n' + inspect.getsource(m.DoclingLoader.load) + '\\nSOURCE-END\\n')\n"
)
out = subprocess.run(
    ["docker", "exec", "-i", "-w", "/app/backend", container, "python3", "-"],
    input=code,
    capture_output=True,
    text=True,
).stderr
upstream = out.split("SOURCE-BEGIN\n", 1)[-1].split("\nSOURCE-END", 1)[0] if "SOURCE-BEGIN" in out else ""
if not upstream or upstream.strip() != copy.strip():
    print("FAIL DoclingLoader.load differs from DOCLING_LOAD in tests/image/test_docling_limits.py (or was not found)")
    print(upstream or out[-500:])
    sys.exit(1)
print("ok   DoclingLoader.load equals the copy in tests/image/test_docling_limits.py")

# request_firecrawl_json: firecrawl_wait.py wraps it without copying, and its tests run on this copy.
tree = ast.parse((Path(__file__).resolve().parents[2] / "image" / "test_firecrawl_wait.py").read_text())
copy = next(
    ast.literal_eval(n.value)
    for n in tree.body
    if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "REQUEST_FIRECRAWL_JSON" for t in n.targets)
)
code = (
    "import inspect, sys\n"
    "import open_webui.retrieval.web.firecrawl as m\n"
    "f = inspect.unwrap(m.request_firecrawl_json)\n"
    "sys.stderr.write('SOURCE-BEGIN\\n' + inspect.getsource(f) + '\\nSOURCE-END\\n')\n"
)
out = subprocess.run(
    ["docker", "exec", "-i", "-w", "/app/backend", container, "python3", "-"],
    input=code,
    capture_output=True,
    text=True,
).stderr
upstream = out.split("SOURCE-BEGIN\n", 1)[-1].split("\nSOURCE-END", 1)[0] if "SOURCE-BEGIN" in out else ""
if not upstream or upstream.strip() != copy.strip():
    print(
        "FAIL request_firecrawl_json differs from REQUEST_FIRECRAWL_JSON in tests/image/test_firecrawl_wait.py "
        "(or was not found)"
    )
    print(upstream or out[-500:])
    sys.exit(1)
print("ok   request_firecrawl_json equals the copy in tests/image/test_firecrawl_wait.py")
