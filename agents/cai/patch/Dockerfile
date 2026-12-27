# CAI 6dc7925 + one-line fix for openai>=3.x: ResponseUsage.input_tokens_details requires cache_write_tokens.
# CAI's streamed path builds input_tokens_details without it -> pydantic "Field required" on every streamed turn
# (seen with a streaming OpenAI-compatible endpoint). No network needed for this layer.
FROM arena/cai:6dc7925-py312
RUN F=/opt/cai/lib/python3.12/site-packages/cai/sdk/agents/models/openai_chatcompletions.py && \
    grep -q '"cache_write_tokens": 0' "$F" || \
    sed -i 's/^\(\s*\)"prompt_tokens": input_tokens,$/\1"prompt_tokens": input_tokens,\n\1"cache_write_tokens": 0,/' "$F" && \
    grep -c '"cache_write_tokens": 0' "$F"
