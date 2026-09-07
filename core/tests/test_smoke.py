from django.test import TestCase


class IndexTests(TestCase):
    def test_index_says_it_works(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "работает")
