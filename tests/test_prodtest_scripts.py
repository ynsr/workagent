def test_validate_smoke_plan(tmp_path):
    from workagent import prodtest_scripts as ps
    plan = tmp_path / "p.yaml"
    man = tmp_path / "m.yaml"
    plan.write_text("plan_version: 1\nissue: IPG-1\nsummary: s\nrisk: {level: low}\nchange_kinds: [refactor]\nbudget: {max_cases: 3, max_minutes: 15}\nnot_covered: []\nsmoke: []\ncases: []\n")
    out = ps.run_validate(str(plan), None)
    assert out["valid"] is False  # no cases and no smoke refs
    assert any("neither cases" in e for e in out["errors"])


def test_validate_sql_schema_and_extended_expect_types(tmp_path):
    from workagent import prodtest_scripts as ps
    plan = tmp_path / "p.yaml"
    plan.write_text(
        """plan_version: 1
issue: IPG-1142
summary: Verify schema and extended expect types
risk: {level: medium}
change_kinds: [db_migration]
budget: {max_cases: 5, max_minutes: 15}
not_covered: []
smoke: []
cases:
  - id: TC1
    title: Schema and body checks
    kind: acceptance
    priority: must
    safety: read-only
    subject: merchant-smoke
    covers: {acceptance: [AC1]}
    if_fails: {severity: medium, suspect_hint: code}
    steps:
      - id: S1
        tool: sql
        request:
          op: schema
          kind: table
          object: payments
        expect:
          - {type: schema_contains, value: status}
          - {type: schema_not_contains, value: legacy_col}
      - id: S2
        tool: admin_api
        request: {method: GET, path: /health}
        expect:
          - {type: body_not_contains, value: error}
          - {type: no_responder, value: false}
      - id: S3
        tool: solr
        request: {op: select, collection: orders}
        expect:
          - {type: solr_numfound, gte: 1}
          - {type: solr_field, field: id}
          - {type: facet_count, gte: 0}
      - id: S4
        tool: metrics
        request: {method: GET, endpoint: /actuator/prometheus}
        expect:
          - {type: metric_value, gte: 0}
          - {type: p95_lt, value: 500}
      - id: S5
        tool: storage
        request: {op: head, bucket: receipts, path: test.pdf}
        expect:
          - {type: object_exists, value: true}
"""
    )
    out = ps.run_validate(str(plan), None)
    assert out["valid"] is True, out["errors"]
    assert out["errors"] == []


def test_validate_rejects_system_catalog_sql_and_invalid_schema_expect(tmp_path):
    from workagent import prodtest_scripts as ps
    plan = tmp_path / "p.yaml"
    plan.write_text(
        """plan_version: 1
issue: IPG-1142
summary: Invalid SQL catalog query
risk: {level: low}
change_kinds: [db_migration]
budget: {max_cases: 3, max_minutes: 15}
not_covered: []
smoke: []
cases:
  - id: TC1
    title: Forbidden catalog query
    priority: must
    safety: read-only
    steps:
      - id: S1
        tool: sql
        request:
          query: "SELECT * FROM information_schema.tables"
        expect:
          - {type: schema_contains, value: payments}
"""
    )
    out = ps.run_validate(str(plan), None)
    assert out["valid"] is False
    assert any("system catalogs" in e for e in out["errors"])
    assert any("requires sql with op: schema" in e for e in out["errors"])
