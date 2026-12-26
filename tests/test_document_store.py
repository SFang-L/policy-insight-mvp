import unittest

from policy_engine.document_store import DocumentReferenceError, DocumentStore


def document(document_id, content, url=None, source_type="upload"):
    scope = {"upload": "fulltext", "demo": "demo-summary"}[source_type]
    return {
        "id": document_id,
        "title": document_id,
        "sourceType": source_type,
        "url": url,
        "publisher": "用户上传",
        "publishedAt": None,
        "content": content,
        "contentScope": scope,
        "snippet": content[:20],
        "official": False,
        "provider": source_type,
        "acquiredAt": "2026-07-15T00:00:00+00:00",
        "selected": True,
    }


class DocumentStoreTests(unittest.TestCase):
    def test_unverified_search_fulltext_is_rejected(self):
        store = DocumentStore()
        item = document("search-fulltext", "政策正文", source_type="upload")
        item.update(
            {
                "sourceType": "search",
                "contentScope": "fulltext",
                "official": True,
                "sourceVerified": False,
            }
        )
        with self.assertRaisesRegex(DocumentReferenceError, "最终来源核验"):
            store.register(item)

    def test_total_content_limit_evicts_oldest_reference(self):
        store = DocumentStore(capacity=10, max_content_bytes=100)
        first = store.register(document("first", "a" * 60))
        second = store.register(document("second", "b" * 60))
        with self.assertRaisesRegex(DocumentReferenceError, "失效"):
            store.resolve([{"id": first["id"], "documentToken": first["documentToken"]}])
        resolved = store.resolve([{"id": second["id"], "documentToken": second["documentToken"]}])
        self.assertEqual(resolved[0]["id"], "second")

    def test_non_allowlisted_demo_private_url_is_rejected(self):
        store = DocumentStore()
        with self.assertRaises(DocumentReferenceError):
            store.register(document("demo", "演示材料正文", "http://127.0.0.1/private", "demo"))

    def test_registration_preserves_default_selection_state(self):
        store = DocumentStore()
        item = document("not-ready", "仅摘要")
        item["selected"] = False
        registered = store.register(item)
        self.assertFalse(registered["selected"])


if __name__ == "__main__":
    unittest.main()
