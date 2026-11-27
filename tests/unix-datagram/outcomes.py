"""Exit codes are labels, not a numeric severity scale."""
def aggregate(codes):
    codes = list(codes)
    if not codes or 2 in codes:
        return 2  # a required fixture/toolchain could not qualify
    if any(code not in (0, 3) for code in codes):
        return 1  # assertion, crash, signal, or unexpected exit
    return 3 if 3 in codes else 0

def host_outcome(statuses, setup_failures=False):
    labels = {'PASS': 0, 'MISSING_PRIMARY': 3, 'SETUP_FAILURE': 2,
              'FAIL': 1, 'FIXTURE_FAILURE': 1}
    return aggregate(([2] if setup_failures else []) +
                     [labels.get(status, 1) for status in statuses])
