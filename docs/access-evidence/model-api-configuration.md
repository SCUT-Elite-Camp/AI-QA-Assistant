# Model API configuration

Administrators use **Settings → Model & API** to enter an OpenAI-compatible
Chat Completions base URL, the provider's exact model ID, and its API key.
These settings are shared by the server, not private per-user credentials.
Ordinary signed-in users can chat but cannot read, test or change shared settings.

Presets fill only endpoint addresses. They do not configure a workstation proxy
on the server or promise access to a particular model. Native Anthropic Messages
endpoints are not Chat Completions endpoints; use a compatible gateway if needed.

**Test Connection** sends a short text-generation request without saving changes.
HTTP 200 with empty/malformed choices is a failure. This check does not establish
tool-calling or grounding quality. Fast knowledge answers require JSON output;
Thinking additionally requires native tool calling. Provider/network errors are
reported as failures, never substituted with fake answers.

**Save** applies the endpoint, credential and model to both Fast and Thinking.
Blank API key preserves the existing key only for the same provider hostname;
changing hosts requires entering the new provider's key. Configure a proxy only
if it is reachable from the server. Blank proxy clears the application override;
deployment HTTP(S)_PROXY variables, if present, still apply.

Production deployments should set `LLM_CONFIG_PATH=/var/lib/aiqa/config/llm.env`
to a private path writable by the Agent service account. The application writes
this file atomically with owner-only permissions and loads its allowlisted model
keys after deployment environment settings on restart. It never overrides source
permissions, authentication or internal secrets from this file. Keep the file
outside release archives and Git. Without this option the existing development
agent/root `.env` behavior remains. A failed write does not change runtime settings.

The current single-process deployment refreshes its application container after
save. Multi-worker/shared deployments require coordinated configuration rollout;
this endpoint alone does not update other running processes.
