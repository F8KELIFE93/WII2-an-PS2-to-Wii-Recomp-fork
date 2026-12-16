// Strict builds without translated IOP code register an empty table. The
// runtime then reports the first guest PC that has no native instruction.
bool register_generated_iop() { return true; }
bool register_generated_iop_modules() { return true; }
