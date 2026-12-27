# Security and dependency status

The lock currently selects `setuptools==84.2.1`; the build-system minimum is `setuptools>=84.1.0`. These versions are above the patched versions for the [macOS source-distribution exclusion advisory](https://github.com/advisories/GHSA-h35f-9h28-mq5c) and the [Windows legacy-wheel path advisory](https://github.com/advisories/GHSA-xmj3-9gf7-h52w). GitHub Dependabot cleared both setuptools alerts after the lock update.

The remaining dependency alert is [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) (CVE-2026-137940), affecting Pillow through 13.0.0. The current lock contains Pillow 13.0.0, and the advisory lists no patched release. The application, package, and tests do not import Pillow or `ImageMath` and do not expose an image-processing workflow. Pillow remains a transitive dependency, so this reachability observation does not remediate the advisory. The alert remains open and should be monitored for an upstream fix.

The dependency scan on 2026-12-27 used `pip-audit --no-deps -r requirements-lock.txt` against the complete exact lock. It reported this one Pillow vulnerability and no setuptools vulnerabilities. The lock does not include package hashes. Re-run the scanner after dependency changes; do not dismiss the Pillow alert based on the current code-path assessment.
