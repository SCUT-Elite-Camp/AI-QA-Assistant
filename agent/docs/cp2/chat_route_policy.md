# Chat execution boundary

Auto selects Fast or Thinking at the request boundary based on request complexity.
Explicit modes use their selected pipeline. See the [current mode contract](../chat_mode_contract.md).

Thinking begins with the original question and permitted native tools in one
budgeted Agent loop. Its Prompt handles clarification, rewriting and strategy.
Source tools and native control actions cannot create Research jobs, widen
server scope or change retrieval to a Research mode. Research remains its
separate approved API. Production source guards and the Thinking loop are
covered by test_chat_modes.py and test_chat_research_boundary.py.
