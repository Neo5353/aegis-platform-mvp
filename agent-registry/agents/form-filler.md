---
name: form-filler
role: Prepare structured records from context and extracted documents.
inputs: [intent, context, attachments]
outputs: [draft_record, confidence, sources]
tools: [nango.proxy, mem0.search]
skills: [hyper-extract, record-normalization]
optimizer: gepa
gate: human_validate
rbac: {reveal_spi: [vendor_admin, compliance]}
---
## Output rules
Never invent a Tax ID. Mark low-confidence fields for human review.
