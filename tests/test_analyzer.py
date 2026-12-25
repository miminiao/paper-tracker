import os
import unittest
from unittest.mock import patch

from paper_tracker import analyzer


class LLMThinkingConfigTests(unittest.TestCase):
    def test_deepseek_keeps_its_native_thinking_switch(self):
        with patch.dict(os.environ, {
            "LLM_PROVIDER": "deepseek",
            "LLM_THINKING_ENABLED": "0",
        }, clear=True):
            self.assertEqual(
                analyzer.thinking_request_options(),
                {"extra_body": {"thinking": {"type": "disabled"}}},
            )

        with patch.dict(os.environ, {
            "LLM_PROVIDER": "deepseek",
            "LLM_THINKING_ENABLED": "1",
        }, clear=True):
            self.assertEqual(
                analyzer.thinking_request_options(),
                {"extra_body": {"thinking": {"type": "enabled"}}},
            )

    def test_qwen_model_studio_uses_enable_thinking(self):
        with patch.dict(os.environ, {
            "LLM_PROVIDER": "qwen",
            "LLM_THINKING_ENABLED": "0",
        }, clear=True):
            self.assertEqual(
                analyzer.thinking_request_options(),
                {"extra_body": {"enable_thinking": False}},
            )

        with patch.dict(os.environ, {
            "LLM_PROVIDER": "qwen",
            "LLM_THINKING_ENABLED": "1",
        }, clear=True):
            self.assertEqual(
                analyzer.thinking_request_options(),
                {"extra_body": {"enable_thinking": True}},
            )

    def test_qwen_vllm_uses_chat_template_kwargs(self):
        with patch.dict(os.environ, {
            "LLM_PROVIDER": "qwen-vllm",
            "LLM_THINKING_ENABLED": "0",
        }, clear=True):
            self.assertEqual(
                analyzer.thinking_request_options(),
                {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}},
            )

    def test_auto_detects_qwen_model_studio_from_endpoint(self):
        with patch.dict(os.environ, {
            "LLM_PROVIDER": "auto",
            "OPENAI_API_BASE_URL": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            "OPENAI_API_MODEL": "qwen-plus",
        }, clear=True):
            self.assertEqual(analyzer.configured_llm_provider(), "qwen")
            self.assertEqual(
                analyzer.thinking_request_options(),
                {"extra_body": {"enable_thinking": False}},
            )

    def test_auto_detects_deepseek_from_endpoint(self):
        with patch.dict(os.environ, {
            "LLM_PROVIDER": "auto",
            "OPENAI_API_BASE_URL": "https://api.deepseek.com",
            "OPENAI_API_MODEL": "deepseek-chat",
        }, clear=True):
            self.assertEqual(analyzer.configured_llm_provider(), "deepseek")
            self.assertEqual(
                analyzer.thinking_request_options(),
                {"extra_body": {"thinking": {"type": "disabled"}}},
            )

    def test_auto_detects_qwen_from_model_name(self):
        with patch.dict(os.environ, {
            "LLM_PROVIDER": "auto",
            "OPENAI_API_BASE_URL": "https://llm.example.com/v1",
            "OPENAI_API_MODEL": "qwen3.5-plus",
        }, clear=True):
            self.assertEqual(analyzer.configured_llm_provider(), "qwen")

    def test_auto_prefers_known_endpoint_over_conflicting_model_name(self):
        with patch.dict(os.environ, {
            "LLM_PROVIDER": "auto",
            "OPENAI_API_BASE_URL": "https://api.deepseek.com/v1",
            "OPENAI_API_MODEL": "qwen-plus",
        }, clear=True):
            self.assertEqual(analyzer.configured_llm_provider(), "deepseek")

    def test_unknown_openai_compatible_endpoint_gets_no_vendor_extension(self):
        with patch.dict(os.environ, {
            "LLM_PROVIDER": "auto",
            "OPENAI_API_BASE_URL": "https://llm.example.com/v1",
            "OPENAI_API_MODEL": "custom-model",
        }, clear=True):
            self.assertEqual(analyzer.configured_llm_provider(), "openai-compatible")
            self.assertEqual(analyzer.thinking_request_options(), {})

    def test_invalid_provider_is_rejected(self):
        with patch.dict(os.environ, {"LLM_PROVIDER": "unknown"}, clear=True):
            with self.assertRaisesRegex(ValueError, "LLM_PROVIDER"):
                analyzer.configured_llm_provider()


if __name__ == "__main__":
    unittest.main()
