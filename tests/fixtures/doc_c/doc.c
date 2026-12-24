/**
 * @file doc.c
 * @brief Documentation coverage fixture.
 */
#include "doc.h"

/** Block Doxygen. */
int block_doc(int x) { return x + 1; }

/// Line Doxygen.
int line_doc(int x) { return x + 2; }

/*! Qt-style Doxygen. */
int bang_doc(int x) { return x + 3; }

/* Plain comment, not documentation. */
int plain(int x) { return x + 4; }

int header_doc(int x) { return x + 5; }

/** Static, so not public. */
static int hidden(int x) { return x + 6; }

int undocumented(int x) { return hidden(x); }
