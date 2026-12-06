"""Priority scorer evaluation (P6-T4): the shipped rules against D9 operational priorities.

The labels are the help-desk company's own priorities, set during operations: **weak labels**
for a B2B software help desk, not ResolveAI's e-commerce tickets and not a judgement of what the
priority should have been. Agreement with them is reported; accuracy is not claimed. Nothing is
tuned: the scorer is ``backend/ml_runtime/priority.py`` exactly as shipped.
"""
