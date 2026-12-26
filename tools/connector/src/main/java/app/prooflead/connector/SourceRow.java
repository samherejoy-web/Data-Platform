package app.prooflead.connector;

import java.util.List;

/** The text of each cell, and the key of the row. The key is null if the table has no key. */
record SourceRow(List<String> values, List<String> key) {}
