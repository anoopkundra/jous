# Synthetic Development preview

`JOUS_SYNTHETIC_PREVIEW=true` enables a server-controlled, read-only synthetic preview. It defaults off; no browser input can turn it on. This switch is not authentication or access control. Do not expose the preview until a separate hosting access boundary is in place.

The application renders fixed synthetic project, task, economics and provider data through the existing API contracts. No project creation, task execution or provider credential entry is available. Unknown requests and mutations are rejected, with no operational API fallback. Data is fixed in memory and resets on process restart. No Supabase, database, provider or secret-manager credentials are needed in preview mode. Synthetic identity does not test real Supabase authentication or session behavior.

The preview requires separate deployment review and does not authorize backend operation, migrations, Step 7, hosting changes or deployment.
