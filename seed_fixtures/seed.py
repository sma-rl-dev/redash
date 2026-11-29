#!/usr/bin/env python3
"""Deterministic tester-env seed for Redash (prospect stage).

Creates, via the running server's REST API (session auth as admin):
  data source "Sales Warehouse" (pg -> compose postgres, trust auth, user postgres)
  query "Monthly Revenue by Region" (published, grouped monthly totals)
  query "Orders Missing Region (edge case)" (published, returns 0 rows by design)
  dashboard "Q1 Sales Overview" (published, chart + table widgets)

The optional "with-probe" profile additionally creates:
  query "Region Notes Probe" (published, 8 rows with NULL text column "note";
    default TABLE visualization has allowHTML enabled on "note")

Profiles keep the original db437959 two-query catalog by default. Only the
NULL/HTML table and tags-sort scenarios use "with-probe"; the CLI selects the
profile from TESTER_ENV_SCENARIO or REDASH_SEED_PROFILE.

Idempotent after reset (fresh DB: exact same ids/names). Re-running without
reset is also safe: existing objects are found by name and updated in place,
never duplicated.

Usage: seed.py --base-url http://localhost:5001 --email admin@example.com --password adminadmin123
"""
import argparse
import hashlib
import json
import re
import sys
import time
import urllib.request
import urllib.parse
import http.cookiejar


Q1_SQL = (
    "SELECT date_trunc('month', ordered_on) AS month, region, SUM(amount) AS total "
    "FROM seed_sales GROUP BY 1, 2 ORDER BY 1, 2"
)
Q2_SQL = "SELECT * FROM seed_sales WHERE region IS NULL"
Q3_SQL = "SELECT id, region, NULL::text AS note FROM seed_sales ORDER BY id LIMIT 8"

CHART_OPTIONS = {
    "globalSeriesType": "column",
    "sortX": True,
    "legend": {"enabled": True},
    "yAxis": [{"type": "linear"}],
    "xAxis": {"type": "datetime", "labels": {"enabled": True}},
    "series": {"stacking": None},
    "seriesOptions": {"total": {"type": "column", "yAxis": 0, "zIndex": 0, "index": 0}},
    "columnMapping": {"month": "x", "total": "y", "region": "series"},
}

# Dashboard grid is 12 columns wide (client/app/config/dashboard-grid-options);
# widget sizes mirror each viz type's UI defaults (viz-lib chart/table).
# Widgets MUST carry options.position: without it both widgets default to the
# same cell and overlap exactly, so the dashboard page shows only the table
# with the chart hidden underneath it.
CHART_WIDGET_POS = {"col": 0, "row": 0, "sizeX": 6, "sizeY": 8}
TABLE_WIDGET_POS = {"col": 6, "row": 0, "sizeX": 6, "sizeY": 14}


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))

    def _req(self, method, path, data=None):
        body = json.dumps(data).encode() if data is not None else None
        r = urllib.request.Request(self.base + path, data=body, method=method)
        if body is not None:
            r.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(r, timeout=60) as resp:
                raw = resp.read().decode()
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            try:
                return e.code, json.loads(raw) if raw else None
            except Exception:
                return e.code, {"raw": raw}

    def get(self, path):
        return self._req("GET", path)

    def post(self, path, data):
        return self._req("POST", path, data)

    def delete(self, path):
        return self._req("DELETE", path)

    def login(self, email, password):
        with self.opener.open(self.base + "/login", timeout=30) as resp:
            html = resp.read().decode()
        m = re.search(r'csrf_token" value="([^"]+)"', html)
        token = m.group(1) if m else ""
        payload = urllib.parse.urlencode(
            {"email": email, "password": password, "csrf_token": token}
        ).encode()

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        no_redir = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cj), NoRedirect
        )
        r = urllib.request.Request(self.base + "/login", data=payload, method="POST")
        try:
            with no_redir.open(r, timeout=30) as resp:
                code = resp.status
        except urllib.error.HTTPError as e:
            code = e.code
        if code not in (301, 302, 303):
            raise SystemExit("login failed, status=%s" % code)


def find_by_name(items, name):
    for it in items:
        if it.get("name") == name:
            return it
    return None


def wait_job(client, job_id, tries=60):
    for _ in range(tries):
        code, job = client.get("/api/jobs/%s" % job_id)
        if code != 200:
            raise SystemExit("job lookup failed: %s %s" % (code, job))
        st = job["job"]["status"]
        if st == 3:  # success
            return job["job"]
        if st == 4:  # error
            raise SystemExit("query execution failed: %s" % job["job"].get("error"))
        time.sleep(3)
    raise SystemExit("query execution timed out (job %s)" % job_id)


def run_and_attach(client, ds_id, sql, query_id=None, max_age=0, apply_auto_limit=False):
    """Execute SQL through the worker; optionally attach result to a query."""
    payload = {
        "data_source_id": ds_id,
        "query": sql,
        "max_age": max_age,
        "query_id": query_id or "adhoc",
    }
    if apply_auto_limit:
        payload["apply_auto_limit"] = True
    code, res = client.post("/api/query_results", payload)
    if code != 200:
        raise SystemExit("query_results failed: %s %s" % (code, res))
    job = res["job"]
    if job["status"] == 3:
        return job.get("query_result_id")
    return wait_job(client, job["id"]).get("query_result_id")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--email", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--profile", choices=("base", "with-probe"), default="base")
    args = ap.parse_args()

    c = Client(args.base_url)
    c.login(args.email, args.password)

    # 1. Data source (trust auth: user postgres, no password -> omit user/password)
    code, ds_list = c.get("/api/data_sources")
    assert code == 200, ds_list
    ds = find_by_name(ds_list, "Sales Warehouse")
    ds_opts = {"host": "postgres", "port": 5432, "user": "postgres", "dbname": "postgres"}
    if ds is None:
        code, ds = c.post(
            "/api/data_sources",
            {"name": "Sales Warehouse", "type": "pg", "options": ds_opts},
        )
        assert code == 200, ds
        print("data_source created id=%s" % ds["id"])
        ds_id = ds["id"]
    else:
        ds_id = ds["id"]
        code, ds = c.post(
            "/api/data_sources/%d" % ds_id,
            {"name": "Sales Warehouse", "type": "pg", "options": ds_opts},
        )
        assert code == 200, ds
        print("data_source reused id=%s" % ds_id)

    # 2. Queries (published, deterministic SQL). Base keeps the original
    # db437959 two-query catalog; with-probe adds the NULL/HTML probe fixture.
    queries = [
        ("Monthly Revenue by Region", "Monthly order totals per region for Q1 2026.", Q1_SQL),
        ("Orders Missing Region (edge case)", "Edge case: no orders lack a region; expect 0 rows.", Q2_SQL),
    ]
    if args.profile == "with-probe":
        queries.append(("Region Notes Probe", "Probe NULL text cells with an Allow HTML table column; expect 8 rows, note always NULL.", Q3_SQL))
    qids = {}
    code, q_list = c.get("/api/queries")
    assert code == 200, q_list
    if args.profile == "base" and find_by_name(q_list.get("results", []), "Region Notes Probe") is not None:
        raise SystemExit(
            "Region Notes Probe is present but the base profile expects the original "
            "two-query catalog; reset the environment or use --profile with-probe"
        )
    for name, desc, sql in queries:
        q = find_by_name(q_list.get("results", []), name)
        if q is None:
            code, q = c.post(
                "/api/queries",
                {"data_source_id": ds_id, "query": sql, "name": name, "description": desc},
            )
            assert code == 200, (name, code, q)
            print("query created id=%s name=%r" % (q["id"], name))
        else:
            code, q = c.post(
                "/api/queries/%d" % q["id"],
                {"query": sql, "name": name, "description": desc, "version": q["version"]},
            )
            assert code == 200, (name, code, q)
            print("query reused id=%s name=%r" % (q["id"], name))
        # publish (drafts are hidden from list views)
        if q.get("is_draft"):
            code2, q2 = c.post("/api/queries/%d" % q["id"], {"is_draft": False, "version": q["version"]})
            assert code2 == 200, q2
            q = q2
        qids[name] = q["id"]

    # 3. Execute the profile's queries through the worker (exercises real query
    #    path; update_latest_result_by_query_hash links results to the queries).
    for name, _, sql in queries:
        rid = run_and_attach(c, ds_id, sql, query_id=qids[name], max_age=0)
        # refresh latest link (create path does this, but re-seed path needs it too)
        code, q = c.get("/api/queries/%d" % qids[name])
        assert code == 200, q
        code, q = c.post(
            "/api/queries/%d" % qids[name], {"version": q["version"]}
        )
        assert code == 200, q
        print("query executed id=%s result=%s rows" % (qids[name], rid))

    # Extra result for the Monthly Revenue SQL executed with the UI default
    # apply_auto_limit=True. New queries created in the UI carry
    # options.apply_auto_limit=True, so their query_hash covers the SQL with
    # LIMIT 1000 appended and the save-time lookup
    # (update_latest_result_by_query_hash) only matches a result stored under
    # that same limited hash. Without this row, a UI-saved copy of the exact
    # seeded SQL gets latest_query_data_id NULL ("Query has no result").
    # LIMIT 1000 does not truncate the 9 monthly rows.
    rid = run_and_attach(c, ds_id, Q1_SQL, max_age=0, apply_auto_limit=True)
    print("query executed (auto-limit variant) result=%s" % rid)

    # 4. CHART visualization on the monthly query (update default TABLE or create)
    q1 = qids["Monthly Revenue by Region"]
    code, qd = c.get("/api/queries/%d" % q1)
    assert code == 200, qd
    chart = next((v for v in qd.get("visualizations", []) if v["type"] == "CHART"), None)
    if chart is None:
        # reuse the default TABLE vis slot is not possible; create a CHART vis
        code, chart = c.post(
            "/api/visualizations",
            {
                "query_id": q1,
                "name": "Revenue Chart",
                "description": "",
                "type": "CHART",
                "options": CHART_OPTIONS,
            },
        )
        assert code == 200, chart
        print("visualization created id=%s" % chart["id"])
    else:
        code, chart = c.post(
            "/api/visualizations/%d" % chart["id"],
            {"name": "Revenue Chart", "options": CHART_OPTIONS},
        )
        assert code == 200, chart
        print("visualization reused id=%s" % chart["id"])
    chart_id = chart["id"]
    table_vis = next((v for v in qd.get("visualizations", []) if v["type"] == "TABLE"), None)

    # 4b. with-probe only: TABLE visualization on the probe query with Allow
    # HTML on the note column. Deterministic and idempotent: reuse the default
    # TABLE vis slot, preserve existing columns, and only flip allowHTML.
    if args.profile == "with-probe":
        q3 = qids["Region Notes Probe"]
        code, q3d = c.get("/api/queries/%d" % q3)
        assert code == 200, q3d
        probe_table = next((v for v in q3d.get("visualizations", []) if v["type"] == "TABLE"), None)
        assert probe_table is not None, "probe query has no TABLE visualization"
        probe_opts = dict(probe_table.get("options") or {})
        probe_cols = [dict(col) for col in (probe_opts.get("columns") or [])]
        have_names = {col.get("name") for col in probe_cols}
        for missing in ("id", "region", "note"):
            if missing not in have_names:
                probe_cols.append({"name": missing})
        for col in probe_cols:
            if col.get("name") == "note":
                col["allowHTML"] = True
        probe_opts["columns"] = probe_cols
        code, probe_table = c.post(
            "/api/visualizations/%d" % probe_table["id"],
            {"options": probe_opts},
        )
        assert code == 200, probe_table
        print("visualization reused id=%s (probe TABLE, note allowHTML)" % probe_table["id"])

    # 5. Dashboard with chart + table widgets (published). Each widget gets an
    # explicit grid position; without options.position both widgets land on
    # the same cell and the chart is hidden under the table on the page.
    code, d_list = c.get("/api/dashboards")
    assert code == 200, d_list
    dash = find_by_name(d_list.get("results", []), "Q1 Sales Overview")
    if dash is None:
        code, dash = c.post("/api/dashboards", {"name": "Q1 Sales Overview"})
        assert code == 200, dash
        print("dashboard created id=%s slug=%s" % (dash["id"], dash.get("slug")))
    else:
        print("dashboard reused id=%s slug=%s" % (dash["id"], dash.get("slug")))
    dash_id = dash["id"]
    want_widgets = [(chart_id, dict(CHART_WIDGET_POS))]
    if table_vis:
        want_widgets.append((table_vis["id"], dict(TABLE_WIDGET_POS)))
    code, full = c.get("/api/dashboards/%d" % dash_id)
    assert code == 200, full
    for viz_id, pos in want_widgets:
        same = [w for w in full.get("widgets", [])
                if (w.get("visualization") or {}).get("id") == viz_id]
        keep = next(
            (w for w in same
             if all(((w.get("options") or {}).get("position") or {}).get(k) == v
                    for k, v in pos.items())),
            None,
        )
        for w in same:
            if keep is not None and w["id"] == keep["id"]:
                continue
            code, _ = c.delete("/api/widgets/%d" % w["id"])
            assert code in (200, 204), (w["id"], code)
            print("widget removed (stale/duplicate) id=%s" % w["id"])
        if keep is None:
            code, w = c.post(
                "/api/widgets",
                {"dashboard_id": dash_id, "visualization_id": viz_id,
                 "width": 1, "options": {"position": pos}},
            )
            assert code == 200, w
            print("widget created id=%s viz=%s pos=%s" % (w["id"], viz_id, pos))
    code, full = c.get("/api/dashboards/%d" % dash_id)
    assert code == 200, full
    if full.get("is_draft"):
        code, dash = c.post(
            "/api/dashboards/%d" % dash_id,
            {"is_draft": False, "version": full["version"]},
        )
        assert code == 200, dash
        print("dashboard published")

    # 6. Deterministic summary (used by verify + evidence)
    code, q1d = c.get("/api/queries/%d" % q1)
    assert code == 200, q1d
    code, q2d = c.get("/api/queries/%d" % qids["Orders Missing Region (edge case)"])
    assert code == 200, q2d
    code, dd = c.get("/api/dashboards/%d" % dash_id)
    assert code == 200, dd
    wtypes = sorted((w.get("visualization") or {}).get("type")
                    for w in dd.get("widgets", []))
    assert wtypes == ["CHART", "TABLE"], \
        "expected CHART+TABLE dashboard widgets, got %s" % wtypes
    code, qr = c.get("/api/query_results/%d" % q1d["latest_query_data_id"])
    assert code == 200, qr
    rows = (qr.get("query_result", {}).get("data") or {}).get("rows", [])
    assert len(rows) == 9, "expected 9 monthly rows, got %d: %s" % (len(rows), json.dumps(qr)[:300])
    code, qr2 = c.get("/api/query_results/%d" % q2d["latest_query_data_id"])
    assert code == 200, qr2
    rows2 = (qr2.get("query_result", {}).get("data") or {}).get("rows", [])
    assert len(rows2) == 0, "expected 0 edge rows, got %d" % len(rows2)
    query_summary = [
        {"id": q1, "name": "Monthly Revenue by Region", "rows": len(rows)},
        {"id": qids["Orders Missing Region (edge case)"],
         "name": "Orders Missing Region (edge case)", "rows": len(rows2)},
    ]
    if args.profile == "with-probe":
        code, q3d = c.get("/api/queries/%d" % qids["Region Notes Probe"])
        assert code == 200, q3d
        code, qr3 = c.get("/api/query_results/%d" % q3d["latest_query_data_id"])
        assert code == 200, qr3
        rows3 = (qr3.get("query_result", {}).get("data") or {}).get("rows", [])
        assert len(rows3) == 8, "expected 8 probe rows, got %d" % len(rows3)
        assert all(r.get("note") is None for r in rows3), "expected note NULL in every probe row"
        probe_table_check = next((v for v in q3d.get("visualizations", []) if v["type"] == "TABLE"), None)
        assert probe_table_check is not None, "probe query has no TABLE visualization"
        note_col = next(
            (col for col in ((probe_table_check.get("options") or {}).get("columns") or [])
             if col.get("name") == "note"),
            None,
        )
        assert note_col is not None and note_col.get("allowHTML") is True, \
            "probe TABLE visualization must set allowHTML on the note column"
        query_summary.append(
            {"id": qids["Region Notes Probe"], "name": "Region Notes Probe", "rows": len(rows3)}
        )
    summ = {
        "data_source": "Sales Warehouse",
        "profile": args.profile,
        "queries": query_summary,
        "dashboard": {"id": dash_id, "name": "Q1 Sales Overview",
                      "slug": dd.get("slug"), "widgets": len(dd.get("widgets", [])),
                      "widget_types": wtypes},
    }
    print("SEED_SUMMARY " + json.dumps(summ, sort_keys=True))
    if args.profile == "with-probe":
        print("seed OK: 9 monthly rows, edge query 0 rows, probe 8 NULL-note rows, dashboard %d widget(s)" % len(dd.get("widgets", [])))
    else:
        print("seed OK: 9 monthly rows, edge query 0 rows, dashboard %d widget(s)" % len(dd.get("widgets", [])))


if __name__ == "__main__":
    main()
