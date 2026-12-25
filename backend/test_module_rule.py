"""Modules follow the plan unless a person switched them on purpose."""
import unittest

from core.entitlements import effective_module_enabled

INVENTORY = {"slug": "inventory", "is_core": False}
BILLING = {"slug": "pos", "is_core": True}


class ModuleRuleTests(unittest.TestCase):
    def test_untouched_modules_follow_the_plan(self):
        never_touched = {"enabled": False}  # how every row used to start
        self.assertTrue(effective_module_enabled(never_touched, INVENTORY, ["inventory", "kitchen"]))
        self.assertFalse(effective_module_enabled(never_touched, INVENTORY, ["kitchen"]))

    def test_core_modules_are_always_on_unless_switched_off(self):
        self.assertTrue(effective_module_enabled({"enabled": False}, BILLING, []))
        self.assertFalse(effective_module_enabled({"enabled": False, "explicit_toggle": True}, BILLING, []))

    def test_a_deliberate_switch_wins_over_the_plan(self):
        self.assertFalse(effective_module_enabled({"enabled": False, "explicit_toggle": True}, INVENTORY, ["inventory"]))
        self.assertTrue(effective_module_enabled({"enabled": True, "explicit_toggle": True}, INVENTORY, []))
        self.assertTrue(effective_module_enabled(None, INVENTORY, ["inventory"]))


if __name__ == "__main__":
    unittest.main()
