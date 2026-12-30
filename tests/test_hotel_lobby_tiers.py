import unittest
from unittest.mock import Mock
from hotel_setup import TIERS, tier_target
from hotel_entry import TRIAL_TIERS


class LobbyTiers(unittest.TestCase):
    def test_shifted_keys(self):
        v=Mock()
        keys=list(zip(TIERS,(600,870,1097),(510,430,324)))
        rows={20:[('希尔伯特旅馆',117,45)],386:keys}
        v.words.side_effect=lambda img,x,*args:rows.get(x,[])
        for flag,(name,x,y) in zip(('--glory','--hardship','--modernity'),keys):
            self.assertEqual(tier_target(v,None,TRIAL_TIERS[flag]),(x,y))
        for bad in (keys[:2],keys+[keys[1]],keys[:2]+[(TIERS[2],750,300)]):
            rows[386]=bad
            self.assertIsNone(tier_target(v,None,TIERS[1]))
