# Approval rules

- All external writes start human-gated.
- `modify` and `delete` actions are permanently gated.
- `create`, `read`, and `notify` may graduate only after configured clean streaks.
- Any override or downstream incident demotes an auto-commit step back to gated.
- AI Operations owns promotion; Compliance co-signs production promotion.
