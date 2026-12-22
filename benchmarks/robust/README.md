# Robust optimization

Presets of two-stage robust optimization, run through idol_cl. Each validates
idol against the code of a paper, on the same instances:

- `flambard` (`flambard/`): validation of idol against the code of Flambard,
  Arslan and Detienne (2026), section 6.1.2 of the idol paper.
- `subramanyam` (`subramanyam/`): validation of idol against the code of
  Subramanyam (2022), column-and-constraint generation with KKT, dual and
  Lagrangian dual separation.
- `lefebvre` (`lefebvre/`): validation of idol against the codes of Lefebvre,
  Malaguti and Monaci (2024), their branch-and-cut and the CCG code the paper
  compares with.
