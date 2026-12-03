"""Mock LLM server 的自测：确保抓包本身可信。

如果抓包工具有 bug，后面所有隐私断言都是假的。
"""

import json
import os
import sys
import unittest
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mock_llm_server import MockLLM  # noqa: E402


def _post(url, payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read().decode("utf-8")


class MockLLMServerTest(unittest.TestCase):
    def test_non_stream_capture(self):
        with MockLLM(reply="你好") as llm:
            body = _post(
                llm.base_url + "/v1/chat/completions",
                {"model": "m", "messages": [{"role": "user", "content": "机密事项-A"}]},
            )
            self.assertIn("你好", body)
            self.assertEqual(llm.count(), 1)
            self.assertTrue(llm.contains("机密事项-A"))
            llm.assert_present("机密事项-A")
            llm.assert_absent("不存在的字符串")

    def test_stream_capture(self):
        with MockLLM(reply="流式内容ABC") as llm:
            body = _post(
                llm.base_url + "/v1/chat/completions",
                {"model": "m", "stream": True, "messages": [{"role": "user", "content": "X1"}]},
            )
            self.assertIn("[DONE]", body)
            self.assertIn("流式", body)
            self.assertEqual(llm.count(), 1)
            self.assertTrue(llm.contains("X1"))

    def test_reset_and_absence(self):
        with MockLLM() as llm:
            _post(llm.base_url + "/v1/chat/completions", {"messages": [{"role": "user", "content": "要删除的记忆"}]})
            self.assertTrue(llm.contains("要删除的记忆"))
            llm.reset()
            self.assertEqual(llm.count(), 0)
            self.assertFalse(llm.contains("要删除的记忆"))

    def test_messages_flatten(self):
        with MockLLM() as llm:
            _post(
                llm.base_url + "/v1/chat/completions",
                {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]},
            )
            roles = [m["role"] for m in llm.messages()]
            self.assertEqual(roles, ["system", "user"])


if __name__ == "__main__":
    unittest.main()
