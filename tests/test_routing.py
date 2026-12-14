"""Unit tests for intent routing, graph edges and fact extraction (no database needed)."""
import pytest

from app.agents.workflow import classify, route, after_order, after_policy
from app.services.facts import extract_facts, memory_question


@pytest.mark.parametrize('question, intent', [
    ('Where is my order ORD-1003?', 'status'),
    ('Has my order shipped yet?', 'status'),
    ('Check order ORD-1008 please', 'status'),
    ('I want a refund for order ORD-1002', 'refund'),
    ('Please refund ORD-1010, it never arrived', 'refund'),
    ('I want my money back', 'refund'),
    ('What is your return window?', 'policy'),
    ('Can I cancel my order while it is processing? What is the cancellation policy?', 'policy'),
    ('Cancel my order ORD-1008', 'refund'),
    ('How long does it take to get a refund after approval?', 'policy'),
    ('My item arrived damaged, what should I do? damaged item', 'policy'),
    ('What is my name?', 'memory'),
    ('What do you know about me?', 'memory'),
    ('Hello there!', 'general'),
    ('Can you recommend a good laptop bag?', 'general'),
])
def test_classify(question, intent):
    assert classify(question) == intent


@pytest.mark.parametrize('intent, expected', [
    ('refund', 'order_agent'), ('status', 'order_agent'),
    ('policy', 'policy_agent'), ('memory', 'answer_agent'), ('general', 'answer_agent'),
])
def test_supervisor_route(intent, expected):
    assert route({'intent': intent}) == expected


def test_refund_goes_order_then_policy_then_approval():
    assert after_order({'intent': 'refund'}) == 'policy_agent'
    assert after_order({'intent': 'status'}) == 'answer_agent'
    assert after_policy({'intent': 'refund', 'order': {'id': 'ORD-1002'}}) == 'approval_agent'
    assert after_policy({'intent': 'refund', 'order': None}) == 'answer_agent'
    assert after_policy({'intent': 'policy'}) == 'answer_agent'


@pytest.mark.parametrize('text, expected', [
    ('My name is Priya and I live in Penang', {'name': 'Priya'}),
    ('my favourite programming language is Rust.', {'favorite_programming_language': 'Rust'}),
    ('I prefer email notifications', {'notification_preference': 'email'}),
    ('Status of ord 1004?', {'order_id': 'ORD-1004'}),
    ('Nothing personal here', {}),
])
def test_extract_facts(text, expected):
    assert extract_facts(text) == expected


def test_memory_question():
    assert memory_question('What was my order number?')
    assert not memory_question('What is the shipping fee?')
