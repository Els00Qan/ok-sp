"""Character-buff policies choose different shop routes and reroll tempo."""
from collections import Counter
from unittest import TestCase

from vine import shop_order
from vine_roles import ROLE_POLICIES,apply_role_weights,role_policy


class RoleShopPolicies(TestCase):
    played=Counter({'同族':2,'双发':2})

    def order(self,hero,owned=()):
        return shop_order('smart',self.played,owned,hero)

    def test_lawren_never_buys_face_dependent_informants(self):
        face=('加冕','上流阶层','首秀','安可')
        for owned in ((),('加冕','上流阶层')):
            order=self.order(3,owned)
            for name in face:
                self.assertNotIn(name,order)
        self.assertEqual(role_policy(3).name,'劳伦')
        self.assertLess(self.order(3).index('双射之冠'),self.order(3).index('同谋'))
        self.assertIn('偶数至上',self.order(3)[:16])

    def test_afu_prefers_multi_informant_and_single_play_payoffs(self):
        order=self.order(2)
        self.assertEqual(role_policy(2).name,'阿芙')
        self.assertLess(order.index('同谋'),order.index('穷途之冠'))
        self.assertLess(order.index('最后一战'),order.index('穷途之冠'))
        self.assertLess(order.index('双子之冠'),order.index('同乐之冠'))

    def test_rouge_gets_more_early_rerolls_from_extra_clues(self):
        policy=role_policy(1)
        self.assertEqual(policy.name,'红蔷薇')
        self.assertEqual((policy.reroll_min,policy.max_rerolls),(18,4))
        self.assertEqual((role_policy(None) or ROLE_POLICIES[3]).max_rerolls,3)

    def test_unknown_role_and_default_keep_original_order(self):
        self.assertIsNone(role_policy(99))
        self.assertEqual(self.order(None),self.order(99))
        self.assertEqual(apply_role_weights({'加冕':13,'双射之冠':16},None),{'加冕':13,'双射之冠':16})


if __name__=='__main__':
    import unittest
    unittest.main()
