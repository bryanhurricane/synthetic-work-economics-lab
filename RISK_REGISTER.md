# Software risk register

This register records release-specific software risks and their treatment. Acceptance is a bounded decision to tolerate a documented residual risk; it is neither remediation nor a claim that the software is secure in every environment. Risks remain open until their resolution is verified.

**Scope:** The initial local research software release (planned v0.1.0), using synthetic task data. Risk acceptance does not authorize a public hosted deployment, production processing, collection of other participants' data, or a formal experimental freeze or execution.

**Risk owner:** Bryan J. Hill, project owner and researcher.

## Open risks

| ID | Risk | Upstream severity | Treatment | Status | Review trigger |
| --- | --- | --- | --- | --- | --- |
| SWE-SEC-001 | Pillow integer-arithmetic exception in ImageMath (CVE-2026-137940) | Moderate (CVSS v4.0: 5.7) | Accept documented residual risk for the local research release | Open, not remediated | Advisory or dependency change, change in deployment or input-processing scope, and before the next software release |

### SWE-SEC-001: Pillow availability vulnerability

- **Recorded and reviewed:** 2026-12-28.
- **Release candidate assessed:** `b0705b34c22ab2d91d33680fc1305ddad2aef9d2`.
- **Component:** Pillow 13.0.0, a transitive dependency in `requirements-lock.txt`.
- **Advisory:** [CVE-2026-137940 / GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9); [upstream maintainer advisory](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9).
- **Risk scenario:** Specific signed-integer image arithmetic in Pillow can trigger a hardware exception and terminate a process. The advisory reports an availability impact, with no confidentiality or integrity impact identified for this vulnerability.
- **Current exposure:** Code-path review found no direct Pillow or ImageMath import in the application, package, or tests and no exposed image-processing workflow. The dependency remains installed, so this observation limits apparent reachability in the intended local use but does not prove non-exploitability or eliminate supply-chain risk. No patched release was listed in the upstream advisory when reviewed.
- **Existing controls and evidence:** Local operation with synthetic invoice data; no untrusted image-processing workflow; documented dependency lock; open Dependabot finding; dependency and reachability notes in [Security and dependency status](docs/security.md). The recorded dependency scan of 2026-12-27 identified this vulnerability.
- **Treatment decision:** Accept the documented residual risk for this local research software release. The scope of this decision does not extend to public hosting, multi-user deployments, production use, or future image-processing features. The advisory remains open; do not dismiss or mark it remediated solely because the affected functionality is not directly used by the laboratory.
- **Residual risk:** A process availability failure may remain possible if the vulnerable path becomes reachable, including through dependency use or a future feature. Likelihood in the current configuration has not been quantified.
- **Follow-up:** Monitor Dependabot and the upstream advisory. Review before the next software release and whenever a fix becomes available, the dependency graph changes, or the deployment or input-processing scope expands. When an official applicable fix is available, evaluate compatibility, update the dependency lock, run dependency auditing and regression checks, and record the remediation evidence before closing this entry. If a formal experiment has already been frozen, preserve its configuration and records; handle any required security-driven change as an explicit protocol deviation or separately approved revision, not a silent modification.
- **Authority:** The project owner retains responsibility for risk acceptance and release decisions. Acceptance does not imply independent security certification.

## Maintenance

For each additional risk, record its identifier, affected component or process, evidence, consequence, treatment, residual exposure, owner, status, and review trigger. Record changes to risk decisions and closure evidence in subsequent commits. This register complements the [security disclosure](docs/security.md), [experiment protocol](docs/experiment-protocol.md), and [deployment guidance](docs/deployment.md); it does not change their requirements.
