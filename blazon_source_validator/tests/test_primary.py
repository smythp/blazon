"""Expected RED until Phase 3. Never substitutes the shadow for the primary."""
import unittest
import json
import os
import subprocess
import sys
import blazon_source_validator as primary
from .specification import Contract, add_vectors
from .support import ASSETS
from .definition_support import definitions

IMPORT_CHECK_CODE='''import sys
forbidden={'blazon','socket','threading','logging','subprocess','jsonschema','pydantic'}
class ForbiddenImports:
    def find_spec(self,fullname,path=None,target=None):
        if fullname.split('.')[0] in forbidden:
            raise AssertionError('IMPORT_INDEPENDENCE')
        if fullname=='blazon_source_validator.tests' or fullname.startswith('blazon_source_validator.tests.'):
            raise AssertionError('IMPORT_TEST_INDEPENDENCE')
sys.meta_path.insert(0,ForbiddenImports())
before=set(sys.modules)
import blazon_source_validator
if len(sys.argv)>1: __import__(sys.argv[1])
added=set(sys.modules)-before
assert not any(n.split('.')[0] in forbidden for n in added), 'IMPORT_INDEPENDENCE'
assert not any(n=='blazon_source_validator.tests' or n.startswith('blazon_source_validator.tests.') for n in sys.modules), 'IMPORT_TEST_INDEPENDENCE'
print('independent import')
'''


@add_vectors
class PrimaryContract(Contract, unittest.TestCase):
    api = primary


class PrimaryDefinitions(unittest.TestCase):
    def test_import_is_independent_of_games_and_external_runtime_dependencies(self):
        env=dict(os.environ);env.pop('PYTHONPATH',None)
        process=subprocess.run([sys.executable,'-B','-c',IMPORT_CHECK_CODE],env=env,capture_output=True,text=True,timeout=15)
        if process.returncode and (not process.stderr.splitlines() or process.stderr.splitlines()[-1] not in (
                'AssertionError: IMPORT_INDEPENDENCE','AssertionError: IMPORT_TEST_INDEPENDENCE')):
            raise RuntimeError('IMPORT_PROCESS_CRASH:'+process.stderr)
        self.assertEqual(process.returncode,0,'IMPORT_INDEPENDENCE:'+process.stderr)

    def test_packaged_definitions_are_present_and_immutable(self):
        from blazon_source_validator import protocol
        definitions(protocol)
        self.assertFalse(hasattr(protocol, 'register'), 'NO_RUNTIME_RULE_REGISTRY')

    def test_ordered_definition_ids_and_deep_immutability(self):
        from blazon_source_validator import protocol
        expected=json.loads((ASSETS/'definitions.json').read_text())
        literal=tuple((rule,stage,tuple(path),token) for rule,stage,path,token in expected)
        self.assertEqual(definitions(protocol),literal,'PACKAGED_RULE_ORDER_AND_IDS')
