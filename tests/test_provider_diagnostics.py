import io,json,unittest
from urllib.error import HTTPError
from unittest.mock import patch
import atlas_gemini as g

class ProviderDiagnostics(unittest.TestCase):
    def error(self,body):
        return HTTPError('https://example.com',403,'Forbidden',{},io.BytesIO(body.encode()))
    def test_safe_error_classifications(self):
        for message,expected in [('Your project has been denied access. Contact support.','project_access_denied'),('API_KEY_SERVICE_BLOCKED','api_key_restriction'),('organization_model_restricted','organization_model_restricted'),('Access denied. Please check your network settings.','network_access_denied'),('User location is not supported','location_restricted')]:
            e=self.error(json.dumps({'error':{'message':message+' fixture-secret'}}))
            self.assertEqual(g.error_reason(e),expected)
        self.assertEqual(g.error_reason(self.error('arbitrary private body')),'http_403_unclassified')
    def test_search_preserved_if_model_fails(self):
        status={}
        public={'markets':[{'symbol':'BANK_USDT','web_search':{'items':[{'title':'Fixture title','snippet':'Fixture text','url':'https://example.com/source'}]}}]}
        with patch.object(g,'mode',return_value='enabled'),patch.object(g,'reserve',return_value=(True,1)),patch.object(g,'context_for',return_value=(['BANK'],public)),patch.object(g,'request',side_effect=self.error('forbidden')):
            text,selected,memory=g.answer('BANK?',[],[],100000,status)
        self.assertIn('https://example.com/source',text)
        self.assertEqual(status['error'],403)
        self.assertIsNone(memory)
        self.assertNotIn('lastSuccess',status)
if __name__=='__main__':unittest.main()
