"""Independent local HTTP observer for the authorization matrix (review-only).

Oracle: the policy and endpoint inventory of a PRIOR revision, parsed as text
(AST/regex, never imported), so the expected outcome is not the candidate's own.
Observation: real HTTP to a localhost uvicorn child of the candidate tree, a
temporary SQLite database, synthetic JWTs signed with a random per-run secret,
X-Request-ID echo and structured-log correlation for every case.

Not native CI runner attestation, not PostgreSQL, no release authority.
Usage: python qa-engine/authz_http_observer.py --prior <sha> --out <file.json> [--repo <dir>]
"""

from __future__ import annotations

import argparse
import ast
import base64
import collections
import hashlib
import hmac
import http.client
import json
import os
import pathlib
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

IDS = ["anonymous", "passenger", "qa_engineer", "release_manager", "admin"]
USERS = {
    "passenger": (101, "passenger@qahub.io"),
    "qa_engineer": (201, "qa@qahub.io"),
    "release_manager": (301, "release@qahub.io"),
    "admin": (401, "admin@qahub.io"),
    "other_passenger": (9101, "other.passenger@example.test"),
}
ROW = re.compile(r"^\| (GET|POST|PUT|PATCH|DELETE) \| `([^`]+)` \| ([^|]+?) \|", re.M)


def parse_policy(policy_text: str, inventory_text: str) -> dict:
    """{"METHOD /path": (kind, inventory_class, roles, staff)} from policy source text."""
    tree = ast.parse(policy_text)
    const = {
        n.targets[0].id: n.value.value
        for n in tree.body
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and isinstance(n.value, ast.Constant)
        and isinstance(n.value.value, str)
    }
    table = next(
        n.value
        for n in tree.body
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == "POLICY"
    )

    def arg(x):
        return const.get(x.id, x.id) if isinstance(x, ast.Name) else ast.literal_eval(x)

    rules = {}
    for k, v in zip(table.keys, table.values):
        kw = {c.arg: ast.literal_eval(c.value) for c in v.keywords}
        cl = const[v.args[0].id]
        roles = tuple(arg(x) for x in v.args[1:]) if v.func.id == "roles" else ()
        staff = tuple(kw.get("staff", ()) or ()) if v.func.id == "owner" else ()
        rules[k.value] = (v.func.id, cl, roles, staff)
    doc = {f"{m[1]} {m[2]}": m[3] for m in ROW.finditer(inventory_text)}
    if doc != {k: v[1] for k, v in rules.items()}:
        raise ValueError("policy rows and inventory classification differ")
    return rules


def identities(mode: str, kind: str) -> list[str]:
    return IDS + ["other_passenger"] if mode == "app" and kind == "owner" else list(IDS)


def expected_allowed(rules: dict, mode: str, key: str, ident: str) -> bool:
    kind, cl, roles, staff = rules[key]
    if mode == "edge":
        return cl in ("Public read-only", "Public action") or (cl == "Authenticated read" and ident != "anonymous")
    if kind == "public":
        return True
    if ident == "anonymous":
        return False
    if kind == "authenticated":
        return True
    if kind == "roles":
        return ident == "admin" or ident in roles
    if kind == "owner":
        return ident in ("passenger", "admin", *staff)
    raise ValueError(kind)


def expand_cases(rules: dict) -> list[tuple[str, str, str]]:
    return [(m, k, i) for m in ("edge", "app") for k in sorted(rules) for i in identities(m, rules[k][0])]


def judge(mode: str, kind: str, expected: bool, status: int, body) -> dict:
    """Verdict from an observed status/body only: denial recomputed, not taken from the app."""
    denied = status in (401, 403) or (
        status == 404 and ((mode == "app" and kind == "owner") or (mode == "edge" and body == {"detail": "Not found"}))
    )
    ok = denied != expected
    if expected:
        ok = ok and status < 500 and status not in (405, 429)
        if mode == "app" and kind == "owner":
            ok = ok and 200 <= status < 300
    return {"observed_denied": denied, "pass_": ok}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prior", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", default=str(pathlib.Path(__file__).resolve().parents[1]))
    args = ap.parse_args(argv)
    return run(pathlib.Path(args.repo), args.prior, args.out)


def run(REPO: pathlib.Path, PRIOR: str, OUT: str) -> int:
    CAND = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"]).decode().strip()
    dirty = subprocess.check_output(
        [
            "git",
            "-C",
            str(REPO),
            "status",
            "--porcelain",
            "--untracked-files=no",
            "backend",
            "domains",
            "qa-engine",
            "ai-engine",
        ]
    ).strip()
    if dirty:
        raise SystemExit("candidate tree dirty")

    def prior(f):
        return subprocess.check_output(["git", "-C", str(REPO), "show", f"{PRIOR}:{f}"]).decode()

    rules = parse_policy(prior("tests/security/authz_matrix_policy.py"), prior("docs/SECURITY_ENDPOINT_INVENTORY.md"))
    CASES = expand_cases(rules)
    print("oracle routes", len(rules), "cases", len(CASES), flush=True)
    # ---- identities ----
    USERS = {
        "passenger": (101, "passenger@qahub.io"),
        "qa_engineer": (201, "qa@qahub.io"),
        "release_manager": (301, "release@qahub.io"),
        "admin": (401, "admin@qahub.io"),
        "other_passenger": (9101, "other.passenger@example.test"),
    }
    secret = secrets.token_urlsafe(48)

    def enc(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

    def token(role):
        i, e = USERS[role]
        now = int(time.time())
        head = enc(b'{"alg":"HS256","typ":"JWT"}')
        role_claim = "passenger" if role == "other_passenger" else role
        pay = enc(
            json.dumps(
                dict(
                    sub=str(i),
                    email=e,
                    name="Synthetic " + role,
                    role=role_claim,
                    iat=now,
                    exp=now + 1800,
                    iss="qa-intelligence-hub",
                    aud="qa-intelligence-hub-api",
                ),
                separators=(",", ":"),
            ).encode()
        )
        return (
            head
            + "."
            + pay
            + "."
            + enc(hmac.new(secret.encode(), (head + "." + pay).encode(), hashlib.sha256).digest())
        )

    # ---- child process ----
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="authzobs-"))
    dburl = f"sqlite:///{tmp}/obs.db"

    def child_env(mode):
        return {
            "PATH": os.environ["PATH"],
            "HOME": str(tmp),
            "PYTHONPATH": f"{REPO}/backend:{REPO}:{REPO}/qa-engine:{REPO}/ai-engine",
            "PYTHONDONTWRITEBYTECODE": "1",
            "DATABASE_URL": dburl,
            "AI_PROVIDER": "mock",
            "ENVIRONMENT": "development",
            "JWT_SECRET": secret,
            "APP_REVISION": CAND,
            "LOG_LEVEL": "INFO",
            "QA_ORCHESTRATOR_RUN_ENABLED": "false",
            "SEED_ON_START": "false",
            "RATE_LIMIT_AI_PER_MINUTE": "1000000",
            "RATE_LIMIT_QA_POST_PER_MINUTE": "1000000",
        }

    env0 = child_env("app")
    for cmd in (["alembic", "upgrade", "head"],):
        subprocess.run(cmd, cwd=REPO / "backend", env=env0, check=True, capture_output=True)
    subprocess.run(
        [sys.executable, "-B", "-m", "app.db.init_db"],
        cwd=REPO / "backend",
        env={**env0, "SEED_ON_START": "true"},
        check=True,
        capture_output=True,
    )
    # users rows for non-demo identity (FK owner_user_id) are created by the app on first demo use? check later.

    def start(mode):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        code = (
            'import os,uvicorn; from app.main import app; os.environ["APP_ENV"]="'
            + ("production" if mode == "edge" else "development")
            + '"; uvicorn.run(app,host="127.0.0.1",port='
            + str(port)
            + ",access_log=False)"
        )
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", code],
            env=child_env(mode),
            cwd=REPO / "backend",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        logs = []

        def drain():
            for line in proc.stdout:
                logs.append(line.decode(errors="replace").strip())

        threading.Thread(target=drain, daemon=True).start()
        for _ in range(300):
            if proc.poll() is not None:
                raise RuntimeError("startup failed " + str(logs[-5:]))
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("no listener")
        return proc, port, logs

    seq = [0]

    def http_call(port, method, path, ident, rid, body=None, params=None, extra=None):
        hdr = {"X-Request-ID": rid, "Connection": "close"}
        if ident not in (None, "anonymous"):
            hdr["Authorization"] = "Bearer " + token(ident)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            hdr["Content-Type"] = "application/json"
        if params:
            path += "?" + "&".join(f"{k}={v}" for k, v in params.items())
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            c.request(method, path, body=data, headers=hdr)
            r = c.getresponse()
            raw = r.read(1 << 20)
            return r.status, r.getheader("X-Request-ID"), raw
        finally:
            c.close()

    def setup(port, method, path, body, what):
        seq[0] += 1
        st, _, raw = http_call(port, method, path, "passenger", f"setup-{seq[0]:05d}", body)
        assert 200 <= st < 300, f"setup {what} {st} {raw[:300]!r}"
        return json.loads(raw)

    # synthetic payload builders (data only; expectations never come from here)
    sys.path[:0] = [str(REPO / "backend"), str(REPO), str(REPO / "qa-engine"), str(REPO / "ai-engine")]
    from domains.fintech.factories import AccountFactory
    from domains.telecom.factories import CDRFactory, SubscriberFactory
    from domains.telecom.models import SubscriptionStatus

    nseq = iter(range(5000 + (secrets.randbelow(90000)) * 10000, 10**9))

    def get_json(port, path):
        st, _, raw = http_call(port, "GET", path, "passenger", "setup-get")
        assert st == 200, (path, st)
        return json.loads(raw)

    def mk_booking(port):
        fl = max(get_json(port, "/flights"), key=lambda f: f.get("available_seats", 0))
        return setup(
            port,
            "POST",
            "/bookings",
            dict(
                flight_id=fl["id"],
                passenger_name="Matrix Owner",
                passenger_email="passenger@qahub.io",
                seats=1,
                payment_method="CARD",
            ),
            "booking",
        )

    def mk_paid(port):
        b = mk_booking(port)
        setup(port, "POST", "/payments", dict(booking_id=b["id"], method="CREDIT_CARD"), "payment")
        return b

    def mk_patient(port):
        pid = f"MRN-AZO-{next(nseq)}"
        setup(
            port,
            "POST",
            "/healthcare/patients",
            dict(
                resourceType="Patient",
                id=pid,
                active=True,
                name=[dict(family="Matrix", given=["Owner"])],
                gender="female",
                birthDate="1990-01-01",
                ssn_raw="123-45-6789",
            ),
            "patient",
        )
        return pid

    def mk_account(port):
        a = AccountFactory.build(balance=5000.0)
        setup(port, "POST", "/fintech/accounts", a.model_dump(mode="json"), "account")
        return a.account_id

    def mk_order(port):
        ps = get_json(port, "/ecommerce/products")
        p = max(ps, key=lambda x: x.get("stock_quantity", 0))
        return setup(
            port,
            "POST",
            "/ecommerce/checkout",
            dict(
                customer_id="CUST-101",
                customer_email="passenger@qahub.io",
                items=[dict(sku=p["sku"], product_name=p["name"], unit_price=p["price"], quantity=1)],
            ),
            "checkout",
        )["order_id"]

    def mk_sub(port):
        s = SubscriberFactory.build(next(nseq), status=SubscriptionStatus.ACTIVE)
        setup(port, "POST", "/telecom/subscribers", s.model_dump(mode="json"), "subscriber")
        return s.msisdn

    def obs_body(pid):
        return dict(
            resourceType="Observation",
            id=f"OBS-AZO-{next(nseq)}",
            status="final",
            code=dict(coding=[dict(system="http://loinc.org", code="8867-4", display="Heart rate")]),
            subject=dict(reference=f"Patient/{pid}"),
            effectiveDateTime="2026-10-01T10:00:00Z",
            valueQuantity=dict(value=70.0, unit="beats/min", code="/min", system="http://unitsofmeasure.org"),
        )

    def appt_body(pid):
        n = next(nseq)
        h, m = divmod(n % 1440, 60)
        d = 1 + (n // 1440) % 28
        st = f"2031-02-{d:02d}T{h:02d}:{m:02d}:00Z"
        return dict(
            resourceType="Appointment",
            id=f"APPT-AZO-{n}",
            status="booked",
            start=st,
            end=st.replace(":00Z", ":30Z"),
            participant=[
                dict(actor=dict(reference=f"Patient/{pid}"), status="accepted"),
                dict(actor=dict(reference=f"Practitioner/DR-AZO-{n}"), status="accepted"),
            ],
        )

    def owned(port, key):
        """(path, body, params) for an OWNER row against a fresh passenger-owned record."""
        B = {
            "GET /bookings/{booking_id}": lambda: (f"/bookings/{mk_booking(port)['id']}", None, None),
            "GET /bookings/reference/{reference}": lambda: (
                f"/bookings/reference/{mk_booking(port)['reference']}",
                None,
                None,
            ),
            "POST /bookings/{booking_id}/cancel": lambda: (f"/bookings/{mk_booking(port)['id']}/cancel", None, None),
            "POST /payments": lambda: (
                "/payments",
                dict(booking_id=mk_booking(port)["id"], method="CREDIT_CARD"),
                None,
            ),
            "GET /payments/{booking_id}": lambda: (f"/payments/{mk_paid(port)['id']}", None, None),
            "GET /healthcare/patients/{patient_id}": lambda: (f"/healthcare/patients/{mk_patient(port)}", None, None),
            "DELETE /healthcare/patients/{patient_id}/personal-data": lambda: (
                f"/healthcare/patients/{mk_patient(port)}/personal-data",
                None,
                None,
            ),
            "GET /healthcare/observations": lambda: (
                "/healthcare/observations",
                None,
                dict(patient_id=mk_patient(port)),
            ),
            "POST /healthcare/observations": lambda: ("/healthcare/observations", obs_body(mk_patient(port)), None),
            "POST /healthcare/appointments": lambda: ("/healthcare/appointments", appt_body(mk_patient(port)), None),
            "GET /fintech/accounts/{account_id}": lambda: (f"/fintech/accounts/{mk_account(port)}", None, None),
            "GET /fintech/transactions/{account_id}": lambda: (f"/fintech/transactions/{mk_account(port)}", None, None),
            "POST /fintech/transfers": lambda: (
                "/fintech/transfers",
                dict(source_account_id=mk_account(port), destination_account_id=mk_account(port), amount=10.0),
                None,
            ),
            "GET /ecommerce/orders/{order_id}": lambda: (f"/ecommerce/orders/{mk_order(port)}", None, None),
            "PUT /ecommerce/orders/{order_id}/status": lambda: (
                f"/ecommerce/orders/{mk_order(port)}/status",
                dict(status="PROCESSING"),
                None,
            ),
            "POST /ecommerce/refunds": lambda: (
                "/ecommerce/refunds",
                dict(return_id=f"RMA-AZO-{next(nseq)}", order_id=mk_order(port), amount=5.0),
                None,
            ),
            "GET /telecom/subscribers/{msisdn}": lambda: (f"/telecom/subscribers/{mk_sub(port)}", None, None),
            "GET /telecom/subscribers/{msisdn}/cdrs": lambda: (f"/telecom/subscribers/{mk_sub(port)}/cdrs", None, None),
            "POST /telecom/subscribers/{msisdn}/status": lambda: (
                f"/telecom/subscribers/{mk_sub(port)}/status",
                dict(target_status="suspended"),
                None,
            ),
            "POST /telecom/subscribers/{msisdn}/sim-swap": lambda: (
                f"/telecom/subscribers/{mk_sub(port)}/sim-swap",
                dict(new_iccid=f"89310{(n := next(nseq)):014d}", new_imsi=f"310261{n:09d}"),
                None,
            ),
            "POST /telecom/cdr/rate": lambda: (
                "/telecom/cdr/rate",
                dict(
                    cdr=CDRFactory.build_voice_cdr(next(nseq), msisdn=mk_sub(port), duration_seconds=60).model_dump(
                        mode="json"
                    )
                ),
                None,
            ),
        }
        return B[key]()

    # ---- run ----
    rows = []
    openapi = None
    for mode in ("app", "edge"):
        proc, port, logs = start(mode)
        try:
            if mode == "app":
                st, _, raw = http_call(port, "GET", "/openapi.json", "admin", "setup-openapi")
                assert st == 200
                openapi = json.loads(raw)
            ops = {}
            for p, item in openapi["paths"].items():
                for m, op in item.items():
                    if m.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                        ops[f"{m.upper()} {p}"] = op
            assert set(ops) == set(rules), ("openapi vs oracle", sorted(set(ops) ^ set(rules)))

            def probe(key):
                method, path = key.split(" ", 1)
                op = ops[key]
                path = re.sub(r"\{[^}]+\}", "1", path)
                params = {}
                for pr in op.get("parameters", []):
                    if pr["in"] == "query" and pr.get("required"):
                        params[pr["name"]] = 10 if pr["schema"].get("type") == "integer" else "1"
                body = [] if "requestBody" in op else None
                return method, path, body, params or None

            todo = [c for c in CASES if c[0] == mode]
            # reset route last: it wipes shared telecom state in this throwaway child
            todo.sort(key=lambda c: c[1] == "POST /telecom/reset")
            for m, key, ident in todo:
                kind = rules[key][0]
                method = key.split(" ", 1)[0]
                seq[0] += 1
                rid = f"authz-full-{mode}-{seq[0]:05d}"
                if mode == "app" and kind == "owner":
                    path, body, params = owned(port, key)
                else:
                    _, path, body, params = probe(key)
                st, seen, raw = http_call(port, method, path, ident, rid, body, params)
                try:
                    obj = json.loads(raw)
                except ValueError:
                    obj = None
                exp = expected_allowed(rules, mode, key, ident)
                v = judge(mode, kind, exp, st, obj)
                denied, ok = v["observed_denied"], v["pass_"]
                rows.append(
                    dict(
                        stable_id=f"pytest::tests.security.test_authz_matrix::test_authz_matrix[{mode}|{key}|{ident}]",
                        mode=mode,
                        route_template=key,
                        request_path=path,
                        request_query=params,
                        request_body=json.dumps(body) if body is not None else None,
                        identity=ident,
                        expected_allowed=exp,
                        observed_denied=denied,
                        actual_status=st,
                        request_id=rid,
                        correlated_header=seen == rid,
                        body_sha256=hashlib.sha256(raw).hexdigest(),
                        observed_body_raw_b64=base64.b64encode(raw[:4096]).decode(),
                        pass_=ok,
                    )
                )
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            time.sleep(0.3)
            lr = []
            for line in logs:
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                if isinstance(j, dict) and j.get("request_id"):
                    lr.append({**j, "raw_log_sha256": hashlib.sha256(line.encode()).hexdigest()})
            byid = collections.defaultdict(list)
            for j in lr:
                byid[j["request_id"]].append(j)
            for r in rows:
                if r["mode"] != mode:
                    continue
                mm = [
                    j
                    for j in byid.get(r["request_id"], [])
                    if j.get("status_code") == r["actual_status"] and j.get("path") == r["request_path"]
                ]
                r["log_correlated"] = len(mm) == 1
                if len(mm) == 1:
                    r["correlated_log"] = {
                        k: mm[0].get(k)
                        for k in ("request_id", "method", "path", "status_code", "duration_ms", "raw_log_sha256")
                    }
            print(mode, "rows", sum(r["mode"] == mode for r in rows), "log rows", len(lr), flush=True)

    bad = [r for r in rows if not r["pass_"] or not r["correlated_header"] or not r.get("log_correlated")]
    print(
        "TOTAL",
        len(rows),
        "PASS",
        sum(r["pass_"] for r in rows),
        "CORR",
        sum(bool(r.get("log_correlated")) for r in rows),
    )
    print("BAD", len(bad))
    for r in bad[:25]:
        print(
            r["stable_id"],
            "exp_allowed",
            r["expected_allowed"],
            "status",
            r["actual_status"],
            r["correlated_header"],
            r.get("log_correlated"),
            base64.b64decode(r["observed_body_raw_b64"])[:120],
        )
    assert len({r["stable_id"] for r in rows}) == len(CASES)
    pathlib.Path(OUT).write_text(
        json.dumps(
            dict(
                candidate=CAND,
                prior_policy=PRIOR,
                scope="local synthetic HTTP observation of every matrix case; localhost uvicorn child; no protected authority",
                cases=len(CASES),
                observations=rows,
            ),
            sort_keys=True,
            indent=1,
        )
    )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
