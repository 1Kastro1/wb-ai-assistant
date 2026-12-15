"""Size complete model requests, including structured-output overhead."""
import json
import math

MAX_CONTEXT = 16384


def context_window(needed, minimum=0):
    """Reuse one warm 8K runner for ordinary requests; grow only to 16K.

    Ollama 0.11 reloads the runner when num_ctx changes. Rounding each request
    to a different 1K boundary repeatedly spent the CPU deadline on cold loads.
    """
    required=max(8192,needed,minimum)
    if required>MAX_CONTEXT:raise ValueError('Правила слишком длинные для контекста модели')
    return 8192 if required<=8192 else MAX_CONTEXT


def request_tokens(messages, schema=None, predict=512):
    # A more conservative Cyrillic estimate than bytes / 3. Include the schema,
    # chat-template overhead and output reserve, not only the owner rules.
    size = sum(len(message.get('content', '').encode('utf-8')) for message in messages)
    if schema:
        size += len(json.dumps(schema, ensure_ascii=False).encode('utf-8'))
    return math.ceil(size / 2) + predict + 512


def fitting_rule_groups(groups, system_message, payload, schema):
    """Split only between complete policies; never drop conditions or facts."""
    result = []

    def append(group):
        messages = [system_message, {'role': 'user', 'content': json.dumps(
            {**payload, 'owner_rules': group}, ensure_ascii=False) + '\n/no_think'}]
        needed = request_tokens(messages, schema)
        # Prefer small windows on CPU, but keep an indivisible whole policy.
        if needed <= 6144 or (len(group) <= 1 and needed <= MAX_CONTEXT):
            result.append(group)
        elif len(group) > 1:
            middle = len(group) // 2
            append(group[:middle])
            append(group[middle:])
        else:
            raise ValueError('Правила слишком длинные: одно целое правило или данные отзыва не помещаются в контекст модели')

    for group in groups:
        append(group)
    return result


def draft_messages(system, payload, rules, facts, limit=6000):
    """Bound candidate preparation. Full policy verification is still required.

    Whole rules/fact records are included when they fit. This is not an approval
    prompt; the independent verifier receives the original complete policy and
    evidence. Never split a condition or silently truncate the buyer's message.
    """
    body = {**payload, 'owner_rules': [], 'verified_facts': []}
    def messages():
        return [{'role': 'system', 'content': system},
                {'role': 'user', 'content': json.dumps(body, ensure_ascii=False, separators=(',', ':'))}]
    # Reserve the provider's variant request and structured output schema.
    if request_tokens(messages(), predict=768) > MAX_CONTEXT - 1024:
        raise ValueError('Правила слишком длинные: исходные данные отзыва превышают контекст модели')
    # Evidence must not be crowded out by editorial policies. Required style
    # stays in the payload; every original rule is still independently checked.
    for name, records in (('verified_facts', facts), ('owner_rules', rules)):
        seen = set()
        for record in records:
            # Remove exact duplicate records, not similar facts, clauses,
            # negations or policies. First occurrence retains its priority.
            identity = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            if identity in seen:
                continue
            seen.add(identity)
            body[name].append(record)
            if request_tokens(messages(), predict=768) > limit - 1024:
                body[name].pop()
    return messages()


# Candidate creation is not a verdict. On the shared CPU, reserve less of
# this prompt for supplemental owner rules; the full verifier still receives
# every original rule and fact. Do not remove any buyer or evidence field.
AUTONOMOUS_CANDIDATE_RULE_LIMIT = 3800


def compact_review_candidate(messages, limit=AUTONOMOUS_CANDIDATE_RULE_LIMIT):
    """Focus an internally built review draft prompt, not a verification prompt.

    Retain the complete base payload (including all previously selected facts,
    buyer details, style and repair issues). Select whole supplemental rules
    only; never cut a conditional policy mid-sentence. The base may itself
    exceed the target and is then preserved in full. Callers must still use
    the original full rule/fact sets for their publication checks.
    """
    body = json.loads(messages[-1]['content'])
    rules = body['owner_rules']
    selected = []
    focused = {**body, 'owner_rules': selected}

    def render():
        return [*messages[:-1], {**messages[-1], 'content': json.dumps(
            focused, ensure_ascii=False, separators=(',', ':'))}]

    for rule in rules:
        if rule in selected:
            continue
        selected.append(rule)
        if request_tokens(render(), predict=768) > limit:
            selected.pop()
    # Do not change a short request merely for whitespace or change its
    # established deadline. Long requests keep all non-rule fields exactly.
    return messages if selected == rules else render()
