import json

import httpx
import pytest

from repofix.models.provider import ChatProvider, ProviderPaused


@pytest.mark.parametrize("status",[401,403,429,500])
def test_provider_pauses_without_silent_fallback(settings,status):
    settings.model,settings.api_key="fixture","fixture"
    client=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(status,json={})))
    with pytest.raises(ProviderPaused,match=str(status)):
        ChatProvider(settings,client).decide([])


def test_parse_tool_call_and_usage(settings):
    settings.model,settings.api_key="fixture","fixture"
    def respond(request):
        body=json.loads(request.content)
        assert body["tools"][0]["function"]["name"]=="perform_action"
        return httpx.Response(200,json={"choices":[{"message":{"tool_calls":[{"function":{"name":"perform_action","arguments":'{"kind":"list_files"}'}}]}}],"usage":{"prompt_tokens":12,"completion_tokens":4}})
    decision=ChatProvider(settings,httpx.Client(transport=httpx.MockTransport(respond))).decide([])
    assert decision.action.kind=="list_files" and decision.input_tokens==12 and not decision.estimated


def test_malformed_model_response_paused(settings):
    settings.model,settings.api_key="fixture","fixture"
    client=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={"choices":[]})))
    with pytest.raises(ProviderPaused):
        ChatProvider(settings,client).decide([])


def test_bigmodel_uses_documented_auto_tool_choice(settings):
    settings.model,settings.api_key="glm-4.7-flash","fixture-secret"
    settings.base_url="https://open.bigmodel.cn/api/paas/v4"
    def respond(request):
        assert json.loads(request.content)["tool_choice"]=="auto"
        return httpx.Response(200,json={"choices":[{"message":{"tool_calls":[{"function":{"name":"perform_action","arguments":'{"kind":"list_files"}'}}]}}]})
    result=ChatProvider(settings,httpx.Client(transport=httpx.MockTransport(respond))).decide([])
    assert result.action.kind=="list_files"


def test_provider_error_preserves_code_but_redacts_key(settings):
    settings.model,settings.api_key="fixture","fixture-secret"
    client=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(429,json={"error":{"code":"1305","message":"busy fixture-secret Bearer sensitive-token"}})))
    with pytest.raises(ProviderPaused) as captured:
        ChatProvider(settings,client).decide([])
    message=str(captured.value)
    assert "1305" in message and "busy" in message
    assert "fixture-secret" not in message and "sensitive-token" not in message


def test_output_limit_tool_choice_and_cjk_estimate(settings):
    from repofix.models.provider import estimate_tokens
    settings.model,settings.api_key="fixture","fixture"
    settings.max_output_tokens=1234
    settings.tool_choice="auto"
    seen={}
    def respond(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200,json={"choices":[{"message":{"tool_calls":[{"function":{"name":"perform_action","arguments":'{"kind":"finish"}'}}]}}]})
    ChatProvider(settings,httpx.Client(transport=httpx.MockTransport(respond))).decide([])
    assert seen["max_tokens"]==1234 and seen["tool_choice"]=="auto"
    settings.tool_choice=""
    settings.base_url="https://api.example.com/v1"
    ChatProvider(settings,httpx.Client(transport=httpx.MockTransport(respond))).decide([])
    assert seen["tool_choice"]=={"type":"function","function":{"name":"perform_action"}}
    assert estimate_tokens("测"*200)==200 and estimate_tokens("a"*400)==100
