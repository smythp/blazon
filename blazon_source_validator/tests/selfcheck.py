"""Run only reference/literal/harness qualification, never primary conformance."""
import json
import sys
import unittest
from . import shadow
from .specification import Contract, add_vectors


@add_vectors
class ShadowContract(Contract, unittest.TestCase):
    api = shadow


def main():
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(ShadowContract)
    result=unittest.TextTestRunner(verbosity=1).run(suite)
    print(json.dumps({'kind':'shadow-selfcheck','tests':result.testsRun,
                      'failures':len(result.failures),'errors':len(result.errors),
                      'skips':len(result.skipped),'python':sys.version.split()[0]}))
    return 0 if result.wasSuccessful() and result.testsRun and not result.skipped else 1


if __name__=='__main__':
    raise SystemExit(main())
