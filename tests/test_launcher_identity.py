import unittest
from unittest.mock import patch
from yakindex import launcher

class LauncherIdentityTest(unittest.TestCase):
    def test_reports_running_version_not_client_version(self):
        state={"pid":123,"port":8765,"instance_id":"expected"}
        with patch.object(launcher,"request",return_value={"instance_id":"expected","version":"different-running-version"}):
            actual=launcher.describe(state)
        self.assertEqual(actual["version"],"different-running-version")
        self.assertEqual(actual["state"],"ACTIVE")
        with patch.object(launcher,"request",return_value={"instance_id":"other","version":"untrusted"}), patch.object(launcher,"orphaned",return_value=False):
            actual=launcher.describe(state)
        self.assertIsNone(actual["version"])
        self.assertEqual(actual["state"],"UNREACHABLE")
