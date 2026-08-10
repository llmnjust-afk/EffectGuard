from unittest.mock import Mock

from agentdojo.agent_pipeline.llms.local_llm import chat_completion_request


def test_chat_completion_uses_explicit_seed():
    client = Mock()
    client.chat.completions.create.return_value.choices = [Mock(message=Mock(content="ok"))]
    assert chat_completion_request(client, "model", [], seed=123) == "ok"
    assert client.chat.completions.create.call_args.kwargs["seed"] == 123
