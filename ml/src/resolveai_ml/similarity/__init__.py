"""Similar-ticket evaluation (P6-T2): TF-IDF vs MiniLM vs bge-small, threshold selection.

The relevance labels are the dataset authors' intent labels (ABCD subflow, BANKING77 intent),
used as **weak supervision for intent-level similarity**: two tickets count as relevant when the
authors gave them the same intent. That is not the same as two tickets being duplicates (the same
customer, order or incident), and nothing here measures duplicate-detection accuracy.
"""
