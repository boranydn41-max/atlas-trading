import unittest
from unittest.mock import patch
import atlas_social_identity as s

class SocialIdentityTests(unittest.TestCase):
    def test_bank_known_without_credentials(self):
        with patch.dict('os.environ',{},clear=True):
            text='\n'.join(s.lines('BANK_USDT'))
        self.assertIn('https://x.com/LorenzoProtocol',text)
        self.assertIn('API erişimi yapılandırılmadı',text)
    def test_unknown_is_not_absence(self):
        self.assertIn('hesabın olmadığı anlamına gelmez','\n'.join(s.lines('UNKNOWN_USDT')))
    def test_metadata(self):
        data={'links':{'twitter_screen_name':'@Project_1','telegram_channel_identifier':'project1','subreddit_url':'https://www.reddit.com/r/project1/'}}
        self.assertEqual(s.profile_accounts(data)['X'],'https://x.com/Project_1')
        self.assertEqual(s.profile_accounts({'links':{'twitter_screen_name':'bad/name'}}),{})
    def test_zero_sample_is_not_zero_posts(self):
        text='\n'.join(s.lines('BANK_USDT',samples={'X':{'current':0}}))
        self.assertIn('0 eşleşen özgün örnek (tüm paylaşımlar değil)',text)
if __name__=='__main__':unittest.main()
