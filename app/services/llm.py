from functools import lru_cache
from langchain_aws import ChatBedrock
from langchain_core.messages import SystemMessage, HumanMessage
from app.config import settings
from app.services.aws_client import bedrock_runtime_client
from app import telemetry

@lru_cache(maxsize=1)
def chat_model():
    return ChatBedrock(model_id=settings.bedrock_chat_model, client=bedrock_runtime_client(),
                       region_name=settings.aws_region, model_kwargs={'temperature': 0})

def respond(system, question):
    with telemetry.model_call(settings.bedrock_chat_model, 'llm', 'chat') as call:
        if settings.local_mode:
            from app.services.local_mode import mock_respond
            answer = mock_respond(system, question)
            telemetry.estimate(call, system + question, answer)
            return answer
        message = chat_model().invoke([SystemMessage(content=system), HumanMessage(content=question)])
        usage = getattr(message, 'usage_metadata', None) or {}
        call['input_tokens'] = usage.get('input_tokens')
        call['output_tokens'] = usage.get('output_tokens')
    return _text(message.content)


def _text(output):
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return ' '.join(x.get('text', '') for x in output if isinstance(x, dict)).strip()
    return str(output)
