import io
import json
import unittest
from unittest.mock import patch

from policy_engine.analysis import analyze, build_rule_report
from policy_engine.openai_provider import MAX_MODEL_REQUEST_BYTES, MAX_MODEL_RESPONSE_BYTES, enhance_report, validate_enhancement


def policy_document(source_type="upload"):
    return {
        "id": "doc-1",
        "title": "产业支持办法",
        "sourceType": source_type,
        "url": "https://example.gov.cn/policy/1" if source_type != "upload" else None,
        "publisher": "示例部门",
        "publishedAt": "2026-01-10",
        "content": (
            "为支持产业高质量发展，根据有关规定制定本办法。"
            "本办法适用于本市依法登记的企业。"
            "符合条件的企业可以申请补贴，申请材料应当真实完整。"
            "申报截止日期为2026年12月31日。"
            "申请单位不得提供虚假材料，并承担相应责任。"
        ),
        "contentScope": "fulltext" if source_type == "upload" else ("demo-summary" if source_type == "demo" else "provider-snippet"),
        "snippet": "产业支持办法",
        "official": True,
        "provider": source_type,
        "acquiredAt": "2026-01-10T00:00:00+00:00",
        "selected": True,
    }


class AnalysisTests(unittest.TestCase):
    def test_unverified_search_fulltext_is_never_promoted_to_fact(self):
        document = policy_document("search")
        document.update(
            {
                "contentScope": "fulltext",
                "fetchStatus": "success",
                "sourceVerified": False,
            }
        )
        report = build_rule_report("判断支持条件", [document])
        kinds = [item["kind"] for section in report["sections"] for item in section["items"]]
        self.assertNotIn("fact", kinds)
        self.assertTrue(any("官方最终来源核验" in gap for gap in report["gaps"]))

    def test_report_has_evidence_and_actions(self):
        report = build_rule_report("评估申报机会", [policy_document()])
        self.assertEqual(report["mode"], "rules")
        self.assertEqual(len(report["sections"]), 5)
        self.assertEqual(len(report["identity"]), 5)
        facts = [item for section in report["sections"] for item in section["items"] if item["kind"] == "fact"]
        self.assertTrue(facts)
        self.assertTrue(all(item["evidence"] for item in facts))
        self.assertTrue(any("截止" in action or "材料" in action for action in report["actions"]))

    def test_long_unpunctuated_sentence_is_bounded_in_report(self):
        document = policy_document()
        document["content"] = "支持" + ("长" * 5000)
        report = build_rule_report("资源边界", [document])
        items = [item for section in report["sections"] for item in section["items"]]
        self.assertTrue(all(len(item["text"]) <= 1000 for item in items))
        self.assertTrue(all(len(evidence["quote"]) <= 260 for item in items for evidence in item["evidence"]))

    def test_demo_material_creates_explicit_gap(self):
        document = policy_document("demo")
        report = build_rule_report("研判", [document])
        self.assertTrue(any("离线演示" in gap for gap in report["gaps"]))
        items = [*report["identity"], {"kind": report["summaryKind"], "evidence": report["summaryEvidence"]}, *report["actionItems"]]
        items.extend(item for section in report["sections"] for item in section["items"])
        self.assertFalse(any(item["kind"] == "fact" for item in items))
        self.assertTrue(any(item["kind"] == "inference" for item in items))
        for item in items:
            for evidence in item.get("evidence", []):
                self.assertIn(evidence["quote"], document["content"])

    def test_identity_does_not_treat_incidental_mentions_as_headers(self):
        document = policy_document()
        document["title"] = "国务院"
        document["content"] = "本材料仅引用国务院发布的其他文件和某部委〔2026〕8号，不表示本文件标题或文号。"
        report = build_rule_report("核对身份", [document])
        identity = {item["label"]: item for item in report["identity"]}
        self.assertEqual(identity["文件标题"]["kind"], "inference")
        self.assertEqual(identity["文件标题"]["evidence"], [])
        self.assertEqual(identity["文号"]["kind"], "gap")

    def test_explicit_identity_headers_remain_unverified_metadata(self):
        document = policy_document()
        document["content"] = (
            "产业支持办法\n发布机构：示例部门\n发布日期：2026年1月10日\n"
            "文号：示例〔2026〕1号\n本办法自2026年2月1日起施行。"
        )
        report = build_rule_report("核对身份", [document])
        identity = {item["label"]: item for item in report["identity"]}
        self.assertFalse(any(item["kind"] == "fact" for item in identity.values()))
        self.assertEqual(identity["文件标题"]["kind"], "inference")
        self.assertEqual(identity["文号"]["kind"], "gap")
        self.assertEqual(identity["效力/时效提示"]["kind"], "gap")
        self.assertTrue(all(not item["evidence"] for item in identity.values()))

    def test_referenced_metadata_block_is_not_current_document_identity(self):
        document = policy_document()
        document["title"] = "当前文件"
        document["content"] = (
            "当前文件\n以下内容摘录自另一份文件，仅供参考：\n"
            "发布机构：其他机关\n发布日期：2020年1月1日\n"
            "文号：他文〔2020〕8号\n本文件用于说明当前事项。"
        )
        report = build_rule_report("核对身份", [document])
        identity = {item["label"]: item for item in report["identity"]}
        self.assertEqual(identity["文件标题"]["kind"], "inference")
        self.assertEqual(identity["发布机构/来源"]["kind"], "inference")
        self.assertEqual(identity["发布日期"]["kind"], "inference")
        self.assertEqual(identity["文号"]["kind"], "gap")
        self.assertFalse(identity["发布机构/来源"]["evidence"])
        self.assertFalse(identity["文号"]["evidence"])

    def test_attachment_or_quote_blocks_never_create_identity_facts(self):
        for prefix in ("引用材料：", "附件一：", "以下为上级文件摘录："):
            with self.subTest(prefix=prefix):
                document = policy_document()
                document["title"] = "当前文件"
                document["content"] = (
                    f"{prefix}\n当前文件\n发布机构：其他机关\n"
                    "发布日期：2020年1月1日\n文号：他文〔2020〕8号"
                )
                report = build_rule_report("核对身份", [document])
                self.assertFalse(any(item["kind"] == "fact" for item in report["identity"]))
                self.assertTrue(all(not item["evidence"] for item in report["identity"]))

    def test_multiple_documents_report_relationship_and_date_gaps(self):
        first = policy_document()
        second = policy_document()
        second["id"] = "doc-2"
        second["title"] = "产业支持办法旧版"
        second["publishedAt"] = "2025-01-10"
        report = build_rule_report("比较政策", [first, second])
        self.assertTrue(any("多文件联合研判" in gap for gap in report["gaps"]))
        self.assertTrue(any("发布日期先后" in gap for gap in report["gaps"]))

    def test_unselected_documents_are_rejected(self):
        document = policy_document()
        document["selected"] = False
        with self.assertRaises(ValueError):
            build_rule_report("研判", [document])

    def test_site_boilerplate_is_never_promoted_to_policy_fact(self):
        document = policy_document()
        document["content"] = (
            "小程序 手机版 搜索\n"
            "首页 政策法规 信息公开\n"
            "发送范围 全市各级行政机关\n"
            "本网站不对转载内容真实性作出承诺。\n"
            "主办单位 示例部门 责任编辑：某某\n"
            "本规划明确人工智能产业发展目标、重点任务和保障措施。\n"
            "符合条件的企业可以申请专项支持，申请材料应当真实完整。"
        )
        report = build_rule_report("研判产业影响", [document])
        output = "\n".join(item["text"] for section in report["sections"] for item in section["items"])
        self.assertNotIn("本网站", output)
        self.assertNotIn("主办单位", output)
        self.assertNotIn("责任编辑", output)
        self.assertNotIn("发送范围", output)
        self.assertIn("人工智能产业发展目标", output)
        self.assertTrue(report["summaryEvidence"])
        self.assertIn(report["summaryEvidence"][0]["quote"], output)
        self.assertFalse(any(marker in report["summaryEvidence"][0]["quote"] for marker in ("首页", "发送范围", "主办单位")))

    def test_analyze_without_key_stays_in_rule_mode(self):
        with patch.dict("os.environ", {}, clear=True):
            report, warnings = analyze("研判", [policy_document()])
        self.assertEqual(report["mode"], "rules")
        self.assertEqual(warnings, [])

    @patch.dict("os.environ", {"OPENAI_API_KEY": "test"}, clear=True)
    @patch("policy_engine.openai_provider.enhance_report", side_effect=ValueError("bad model output"))
    def test_invalid_model_output_falls_back_to_rules(self, _mock):
        report, warnings = analyze("研判", [policy_document()])
        self.assertEqual(report["mode"], "rules")
        self.assertTrue(any("模型增强失败" in warning for warning in warnings))

    def test_model_evidence_must_match_selected_document(self):
        document = policy_document()
        raw = {
            "summary": {"text": "该办法可能形成申报机会。", "evidence": [{"documentId": "doc-1", "quote": "本办法适用于本市依法登记的企业。"}]},
            "actions": [{"text": "核对申报条件和材料。", "evidence": [{"documentId": "doc-1", "quote": "符合条件的企业可以申请补贴，申请材料应当真实完整。"}]}],
        }
        normalized = validate_enhancement(raw, [document])
        self.assertEqual(normalized["summary"]["kind"], "inference")
        self.assertEqual(normalized["actions"][0]["evidence"][0]["documentId"], "doc-1")
        raw["summary"]["evidence"][0]["quote"] = "材料中不存在的虚构引文。"
        with self.assertRaises(ValueError):
            validate_enhancement(raw, [document])

    @patch.dict("os.environ", {"OPENAI_API_KEY": "test", "OPENAI_MODEL": "test-model"}, clear=True)
    @patch("policy_engine.openai_provider.enhance_report")
    def test_valid_model_enhancement_is_labeled_and_cited(self, mocked):
        mocked.return_value = {
            "summary": {"text": "模型摘要", "kind": "inference", "evidence": [{"documentId": "doc-1", "quote": "本办法适用于本市依法登记的企业。", "url": None}]},
            "actions": [{"text": "模型行动", "kind": "inference", "evidence": [{"documentId": "doc-1", "quote": "申请材料应当真实完整。", "url": None}]}],
        }
        report, warnings = analyze("研判", [policy_document()])
        self.assertEqual(report["mode"], "model")
        self.assertEqual(report["summaryKind"], "inference")
        self.assertTrue(report["summaryEvidence"])
        self.assertTrue(report["actionItems"][0]["evidence"])
        self.assertEqual(warnings, [])

    @patch.dict("os.environ", {"OPENAI_API_KEY": "test", "OPENAI_MODEL": "test-model"}, clear=True)
    @patch("policy_engine.openai_provider.urllib.request.urlopen")
    def test_openai_adapter_builds_responses_request_and_parses_output(self, urlopen):
        document = policy_document()
        enhancement = {
            "summary": {"text": "该办法适用于本市依法登记的企业。", "evidence": [{"documentId": "doc-1", "quote": "本办法适用于本市依法登记的企业。"}]},
            "actions": [{"text": "核对申请材料。", "evidence": [{"documentId": "doc-1", "quote": "申请材料应当真实完整。"}]}],
        }
        urlopen.return_value = io.BytesIO(json.dumps({"output_text": json.dumps(enhancement, ensure_ascii=False)}).encode())
        result = enhance_report({"summary": "规则报告"}, [document])
        request = urlopen.call_args.args[0]
        request_body = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(request_body["model"], "test-model")
        self.assertEqual(request_body["text"]["format"]["type"], "json_schema")
        self.assertEqual(result["summary"]["kind"], "inference")

    @patch.dict("os.environ", {"OPENAI_API_KEY": "test"}, clear=True)
    @patch("policy_engine.openai_provider.urllib.request.urlopen")
    def test_openai_adapter_rejects_oversized_response(self, urlopen):
        urlopen.return_value = io.BytesIO(b"x" * (MAX_MODEL_RESPONSE_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "2 MB"):
            enhance_report({"summary": "规则报告"}, [policy_document()])

    @patch.dict("os.environ", {"OPENAI_API_KEY": "test"}, clear=True)
    @patch("policy_engine.openai_provider.urllib.request.urlopen")
    def test_openai_adapter_rejects_oversized_final_request(self, urlopen):
        with self.assertRaisesRegex(ValueError, "1 MB"):
            enhance_report({"summary": "x" * (MAX_MODEL_REQUEST_BYTES + 1)}, [policy_document()])
        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
