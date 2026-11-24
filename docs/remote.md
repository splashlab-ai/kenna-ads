# Using Kenna from a remote agent

An agent can use Kenna if it can run scripts on the user's computer or call the local stdio MCP tools. Follow the [host installation guide](hosts.md) and [connect the user's Meta account](local-auth.md).

A host that accepts only remote HTTPS tools would need a separately deployed adapter. This release has no hosted backend, remote HTTP API, or OAuth gateway. Instructions for older versions of `serve`, remote plugin packaging, and web login do not apply.
