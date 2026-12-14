"""S3 round trip, upstream's async Docling path and the pinned upstream function against the owui-image stack (compose.yml).

    uv run python tests/e2e/image/e2e_files.py <some.xlsx>

Exits non-zero on the first failed check that later steps depend on, or at the end for the others.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

BASE = "http://127.0.0.1:18130"
S3_URL = "http://127.0.0.1:" + os.environ.get("S3_HOST_PORT", "18150")
XLSX = Path(sys.argv[1])
STARTED = int(time.time()) - 1
fails: list[str] = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)
    return bool(ok)


def need(ok, what):
    """A check the rest of the script cannot go on without."""
    if not check(ok, what):
        sys.exit(1)


def call(method, path, body=None, token=None, headers=None, raw=False):
    h = dict(headers or {})
    if token:
        h["Authorization"] = "Bearer " + token
    data = body
    if isinstance(body, dict | list):
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    try:
        r = urllib.request.urlopen(urllib.request.Request(BASE + path, data, h, method=method), timeout=120)
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    b = r.read()
    return r.status, (b if raw else json.loads(b or b"null"))


def docker(*args, **kw):
    return subprocess.run(["docker", *args], capture_output=True, text=True, **kw)


email = "admin@example.com"
st, me = call("POST", "/api/v1/auths/signin", {"email": email, "password": "pw-test-1234"})
if st != 200:
    st, me = call("POST", "/api/v1/auths/signup", {"name": "A", "email": email, "password": "pw-test-1234"})
need(st == 200 and isinstance(me, dict) and me.get("token") and me.get("role") == "admin", f"admin signed in ({st})")
tok = me["token"]

payload = XLSX.read_bytes()
boundary = "----b" + uuid.uuid4().hex
body = (
    (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="test.xlsx"\r\n'
        "Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n"
    ).encode()
    + payload
    + f"\r\n--{boundary}--\r\n".encode()
)
st, f = call(
    "POST",
    "/api/v1/files/?process=true&process_in_background=false",
    body,
    tok,
    {"Content-Type": f"multipart/form-data; boundary={boundary}"},
)
need(st == 200 and isinstance(f, dict) and f.get("id"), f"upload xlsx (status {st})")
fid = f["id"]
status = {}
for _ in range(40):
    st, status = call("GET", f"/api/v1/files/{fid}/process/status", token=tok)
    if st == 200 and isinstance(status, dict) and status.get("status") in ("completed", "failed"):
        break
    time.sleep(1)
check(st == 200 and isinstance(status, dict) and status.get("status") == "completed", f"processing completed: {status}")
st, d = call("GET", f"/api/v1/files/{fid}/data/content", token=tok)
check(
    st == 200 and "Leerwohnungsziffer" in json.dumps(d),
    "extracted text comes from the Docling task API stub (upstream DoclingLoader)",
)

# Only this run's requests: the stub's log since the script started.
log = docker("logs", "--since", str(STARTED), "owui-image-docling-stub-1")
stub_log = log.stdout + log.stderr
check(
    all(s in stub_log for s in ("POST /v1/convert/file/async", "GET /v1/status/poll/", "GET /v1/result/")),
    "upstream DoclingLoader used submit, poll and result",
)
check(
    "/v1/convert/file " not in stub_log.replace("/v1/convert/file/async", ""), "no synchronous /v1/convert/file request"
)

# S3 round trip. The endpoint requires signed requests (s3.json): a wrong secret must be refused.
KEY = {"endpoint_url": S3_URL, "aws_access_key_id": "minioadmin", "region_name": "us-east-1"}
s3 = boto3.client("s3", aws_secret_access_key="minioadmin", **KEY)
bad = boto3.client("s3", aws_secret_access_key="wrong-secret", **KEY)
try:
    bad.list_objects_v2(Bucket="owui")
    check(False, "S3 refuses a wrong secret key")
except ClientError as e:
    check(
        e.response["Error"]["Code"] in ("SignatureDoesNotMatch", "AccessDenied", "403"),
        f"S3 refuses a wrong secret key ({e.response['Error']['Code']})",
    )
keys = [o["Key"] for o in s3.list_objects_v2(Bucket="owui").get("Contents", [])]
check(any(fid in k for k in keys), f"object in S3 bucket: {[k for k in keys if fid in k]}")
r = docker(
    "exec",
    "owui-image-owui-1",
    "sh",
    "-c",
    "rm -f /app/backend/owui-data/uploads/*; ls /app/backend/owui-data/uploads | wc -l",
)
check(r.stdout.strip() == "0", "local upload copy deleted")
st, got = call("GET", f"/api/v1/files/{fid}/content", token=tok, raw=True)
check(st == 200 and got == payload, f"download after deleting the local copy returns the xlsx ({st})")
st, _ = call("DELETE", f"/api/v1/files/{fid}", token=tok)
check(st == 200, "delete file")
keys = [o["Key"] for o in s3.list_objects_v2(Bucket="owui").get("Contents", [])]
check(not any(fid in k for k in keys), "object gone from S3 after delete")

# The copy in tests/image/test_tool_result_flow.py must be upstream's function of this image, verbatim.
pinned = subprocess.run(
    [sys.executable, str(Path(__file__).with_name("pinned_source.py")), "owui-image-owui-1"],
    capture_output=True,
    text=True,
)
print(pinned.stdout.strip() or pinned.stderr.strip())
check(pinned.returncode == 0, "pinned upstream function unchanged (pinned_source.py)")
sys.exit(1 if fails else 0)
