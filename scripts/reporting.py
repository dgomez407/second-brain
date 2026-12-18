"""Shared human-readable and JSON reports for automation."""
import json
import sys
from time import perf_counter


class Report:
    def __init__(self, command, as_json):
        self.started = perf_counter()
        self.as_json = as_json
        self.findings = []
        self.data = dict(command=command, checks=[], findings=self.findings)

    def info(self, message):
        if not self.as_json:
            print(message)

    def check(self, name, ok, detail="", path=None, advice="Review this check and rerun."):
        status = "pass" if ok else "fail"
        self.data["checks"].append(dict(name=name, status=status))
        if not ok:
            self.findings.append(dict(severity="error", check=name, path=path,
                                      message=detail or name, remediation=advice))
        self.info(f"[{status.upper()}] {name}" + (f": {detail}" if detail else ""))

    def add_section(self, section, advice, complete=True):
        """Collect one silent diagnostic section into the combined health report."""
        name = section.data["command"]
        if not complete and not section.findings:
            status = "unavailable"
        else:
            status = "failed" if section.findings else "ok"
        self.data.setdefault("sections", {})[name] = status
        self.info(f"[{status.upper()}] {name}")
        if complete and not section.data["checks"]:
            section.check(name, True)
        for check in section.data["checks"]:
            self.data["checks"].append(dict(check, section=name))
        for finding in section.findings:
            self.findings.append(dict(finding, section=name, remediation=advice))
            self.info(f"  {finding['check']}: {finding['message']}")
        if section.findings:
            self.info(f"  {advice}")

    def finish(self, **fields):
        checks = self.data["checks"]
        total = len(checks)
        passed = sum(check["status"] == "pass" for check in checks)
        self.data.update(total=total, passed=passed, failed=total - passed)
        if self.data["command"] == "verify":
            self.info(f"=== Result: {passed}/{total} security checks passed ===")
        if self.as_json:
            self.data.update(fields, status="failed" if self.findings else "ok",
                             duration_ms=round((perf_counter() - self.started) * 1000, 2))
            print(json.dumps(self.data))
        if self.findings:
            sys.exit(1)

    def fail(self, error, name="Preflight", path=None):
        self.check(name, False, str(error), path)
        self.finish()
