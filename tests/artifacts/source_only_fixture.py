"""Source-only request checks shared by objective and editorial cases."""

import json

from tests.provider_wire_fixture import FixedBusinessFactory as _SourceOnlyFactory


def _assert_source_only_call(case, call, group):
    from story_writing_agents.agent_context.accounting import canonical_provider_json
    from tests.providers.fixtures.test_provider_schema_spec import check_schema
    case.assertIs(type(call.contract.factory), _SourceOnlyFactory)
    case.assertTrue(call.contract.factory.original.schema_group_protocol)
    case.assertEqual(call.contract.factory.business_group, group)
    case.assertEqual({owner.variant.group_id for owner in call.contract.semantic_index.owners}, {group})
    case.assertIsNone(call.contract.schema_group_phase)
    encoded = canonical_provider_json(call.schema)
    case.assertLessEqual(len(encoded), 524288)
    case.assertEqual(check_schema(json.loads(encoded)), ())
