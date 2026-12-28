import unittest
from atlas_breakout import permitted

class ShortQuarantineTests(unittest.TestCase):
    def test_altcoin_short_delivery_blocked(self):
        self.assertFalse(permitted('confirmed-break/BANK_USDT/-1/12345'))
        self.assertFalse(permitted('confirmed-break/SKYAI_USDT/-1/12345'))
        self.assertTrue(permitted('confirmed-break/BANK_USDT/1/12345'))
    def test_existing_positions_and_major_alerts_preserved(self):
        self.assertTrue(permitted('confirmed-break/prop/BTC_USDT/-1/12345'))
        self.assertTrue(permitted('research/major/BTC_USDT/15/12345/-1'))
        self.assertTrue(permitted('outcome/confirmed-break/BANK_USDT/-1/12345/SL'))
        self.assertTrue(permitted('cmd/12345'))

if __name__=='__main__':unittest.main()
