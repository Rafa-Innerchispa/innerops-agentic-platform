import configparser
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from inneros_core_runtime import aws_msp_lab_plane as lab

spec = importlib.util.spec_from_file_location('msp_provider', str(Path(__file__).resolve().parents[1] / 'scripts/aws_msp_temporary_credentials.py'))
provider = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provider)


class TemporaryProfileTests(unittest.TestCase):
    def session(self, arn=None, method='custom-process', token='synthetic-test-token'):
        session = MagicMock()
        session.client.return_value.get_caller_identity.return_value = {
            'Account': lab.EXPECTED_ACCOUNT,
            'Arn': arn or 'arn:aws:sts::202111353246:assumed-role/InnerOSMSPLabDeployerRole/test',
        }
        session.get_credentials.return_value.method = method
        session.get_credentials.return_value.get_frozen_credentials.return_value.token = token
        return session

    def test_default_is_separate_deployer(self):
        self.assertEqual(lab.DEFAULT_AWS_PROFILE, 'inneros-msp-deployer')

    def test_boto_uses_named_profile(self):
        with patch('boto3.Session') as factory:
            lab._boto_session()
            factory.assert_called_once_with(region_name='us-east-1', profile_name='inneros-msp-deployer')

    def test_exact_role_and_temporary_provider_accepted(self):
        result = lab._sts_identity(self.session())
        self.assertTrue(result['ok'])
        self.assertEqual(result['principal_type'], 'assumed_role')
        self.assertEqual(result['provider_type'], 'custom-process')
        self.assertIn('InnerOSMSPLabDeployerRole/', result['principal_arn'])

    def test_operator_is_not_a_fallback(self):
        result = lab._sts_identity(self.session('arn:aws:iam::202111353246:user/inneros-msp-operator'))
        self.assertEqual(result['error'], 'limited_deployer_role_required')

    def test_different_role_rejected(self):
        result = lab._sts_identity(self.session('arn:aws:sts::202111353246:assumed-role/OtherRole/test'))
        self.assertEqual(result['error'], 'limited_deployer_role_required')

    def test_similar_prefix_role_rejected(self):
        result = lab._sts_identity(self.session('arn:aws:sts::202111353246:assumed-role/InnerOSMSPLabDeployerRoleOther/test'))
        self.assertEqual(result['error'], 'limited_deployer_role_required')

    def test_static_key_provider_rejected(self):
        result = lab._sts_identity(self.session(method='shared-credentials-file'))
        self.assertEqual(result['error'], 'keyless_temporary_provider_required')

    def test_ambient_keys_rejected(self):
        result = lab._sts_identity(self.session(method='env'))
        self.assertEqual(result['error'], 'keyless_temporary_provider_required')

    def test_missing_session_token_rejected(self):
        result = lab._sts_identity(self.session(token=None))
        self.assertEqual(result['error'], 'temporary_session_required')

    def test_expired_session_fails_without_fallback(self):
        session = self.session()
        session.client.return_value.get_caller_identity.side_effect = RuntimeError('expired')
        result = lab._sts_identity(session)
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'sts_failed')

    def test_deploy_still_requires_approval_before_aws(self):
        with patch.object(lab, '_on_amd_host', return_value=True), patch.object(lab, '_boto_session') as session:
            self.assertEqual(lab.lab_deploy()['error'], 'owner_approval_required')
            session.assert_not_called()

    def test_trigger_still_requires_approval_before_aws(self):
        with patch.object(lab, '_on_amd_host', return_value=True), patch.object(lab, '_boto_session') as session:
            self.assertEqual(lab.lab_trigger()['error'], 'owner_approval_required')
            session.assert_not_called()

    def test_provider_strips_inherited_aws_keys(self):
        with patch.dict(os.environ, {'AWS_ACCESS_KEY_ID': 'synthetic', 'AWS_SECRET_ACCESS_KEY': 'synthetic', 'AWS_SESSION_TOKEN': 'synthetic', 'AWS_PROFILE': 'default'}):
            env = provider.environment()
        for key in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_PROFILE'):
            self.assertNotIn(key, env)
        self.assertEqual(env['AWS_SHARED_CREDENTIALS_FILE'], str(provider.EMPTY_KEYS))
        self.assertEqual(env['AWS_EC2_METADATA_DISABLED'], 'true')

    def test_provider_rejects_source_identity(self):
        with patch.object(provider, 'checked_profile'), patch.object(provider, 'aws_json', return_value={'Account': provider.ACCOUNT, 'Arn': 'arn:aws:iam::202111353246:root'}):
            with self.assertRaisesRegex(RuntimeError, 'source_identity_mismatch'):
                provider.credentials()

    def test_provider_rejects_different_role(self):
        responses = [{'Account': provider.ACCOUNT, 'Arn': provider.USER_ARN}, {'Account': provider.ACCOUNT, 'Arn': 'arn:aws:sts::202111353246:assumed-role/Other/test'}]
        with patch.object(provider, 'checked_profile'), patch.object(provider, 'aws_json', side_effect=responses):
            with self.assertRaisesRegex(RuntimeError, 'assumed_role_identity_mismatch'):
                provider.credentials()

    def test_provider_rejects_long_term_output(self):
        responses = [{'Account': provider.ACCOUNT, 'Arn': provider.USER_ARN}, {'Account': provider.ACCOUNT, 'Arn': provider.ROLE_PREFIX + 'test'}, {'Version': 1, 'AccessKeyId': 'synthetic', 'SecretAccessKey': 'synthetic'}]
        with patch.object(provider, 'checked_profile'), patch.object(provider, 'aws_json', side_effect=responses):
            with self.assertRaisesRegex(RuntimeError, 'temporary_credentials_incomplete'):
                provider.credentials()

    def test_expiry_error_does_not_print_provider_secrets(self):
        err, out = io.StringIO(), io.StringIO()
        with patch.object(provider, 'credentials', side_effect=RuntimeError('temporary_session_unavailable_or_expired')), patch('sys.stderr', err), patch('sys.stdout', out):
            self.assertEqual(provider.main(), 1)
        self.assertEqual(out.getvalue(), '')
        self.assertNotIn('AccessKeyId', err.getvalue())



class ProviderConfigurationTests(unittest.TestCase):
    def check(self, changes=None):
        cfg = configparser.RawConfigParser()
        cfg['profile ' + provider.SOURCE] = {'login_session': provider.USER_ARN}
        cfg['profile ' + provider.ROLE_PROFILE] = {
            'role_arn': provider.ROLE_ARN, 'source_profile': provider.SOURCE,
            'duration_seconds': '3600',
        }
        for section, key, value in changes or []:
            cfg[section][key] = value
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'config'
            with file.open('w') as stream:
                cfg.write(stream)
            with patch.object(provider, 'CONFIG', file):
                return provider.checked_profile()

    def test_expected_keyless_configuration_accepted(self):
        self.assertTrue(self.check())

    def test_root_login_cannot_supply_role(self):
        with self.assertRaisesRegex(RuntimeError, 'owner_deployer_login_required'):
            self.check([('profile ' + provider.SOURCE, 'login_session', 'arn:aws:iam::202111353246:root')])

    def test_different_role_configuration_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'role_configuration_mismatch'):
            self.check([('profile ' + provider.ROLE_PROFILE, 'role_arn', 'arn:aws:iam::202111353246:role/Other')])

    def test_static_keys_in_source_configuration_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'unexpected_credential_source'):
            self.check([('profile ' + provider.SOURCE, 'aws_access_key_id', 'synthetic')])

    def test_recursive_provider_in_role_configuration_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'unexpected_credential_source'):
            self.check([('profile ' + provider.ROLE_PROFILE, 'credential_process', 'untrusted')])

    def test_session_duration_outside_reviewed_configuration_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'role_duration_mismatch'):
            self.check([('profile ' + provider.ROLE_PROFILE, 'duration_seconds', '900')])

    def test_failed_cli_does_not_expose_its_stdout_or_stderr(self):
        result = MagicMock(returncode=1, stdout='private-output', stderr='private-error')
        with patch.object(provider.subprocess, 'run', return_value=result):
            with self.assertRaisesRegex(RuntimeError, '^temporary_session_unavailable_or_expired$'):
                provider.aws_json(provider.SOURCE, 'sts', 'get-caller-identity')

    def test_cli_uses_explicit_json_output_and_isolated_environment(self):
        result = MagicMock(returncode=0, stdout='{"Account":"202111353246"}')
        with patch.object(provider.subprocess, 'run', return_value=result) as execute:
            self.assertEqual(provider.aws_json(provider.SOURCE, 'sts', 'get-caller-identity')['Account'], provider.ACCOUNT)
        args = execute.call_args.args[0]
        self.assertEqual(args[args.index('--output') + 1], 'json')
        self.assertEqual(execute.call_args.kwargs['env']['AWS_SHARED_CREDENTIALS_FILE'], str(provider.EMPTY_KEYS))


if __name__ == '__main__':
    unittest.main(verbosity=2)
