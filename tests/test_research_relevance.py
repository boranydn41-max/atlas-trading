import unittest
from atlas_tavily import relevant

class TestResearchRelevance(unittest.TestCase):
    def test_grass_identity(self):
        rows=[dict(title='Bitrue Coin: Latest News'),dict(title='Jupiter: Latest News'),
              dict(title='Grass (GRASS) token listing'),dict(title='Grass grows in the garden')]
        self.assertEqual(relevant(rows,'GRASS_USDT',{'id':'grass','profile':{'name':'Grass'}}),[rows[2]])
    def test_no_identity(self):
        self.assertEqual(relevant([dict(title='GRASS token')],'GRASS_USDT',{}),[])
    def test_macro_unchanged(self):
        rows=[dict(title='Central bank decision')]
        self.assertEqual(relevant(rows,'MACRO',{}),rows)
