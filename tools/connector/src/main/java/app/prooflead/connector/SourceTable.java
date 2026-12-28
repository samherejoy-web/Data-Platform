package app.prooflead.connector;

import java.util.List;

/** One table or view that the connector can read. */
interface SourceTable {
    String name();

    List<Column> columns();

    /** A text that changes when the columns or the key change. Then old parts are not correct. */
    String layout();

    /** If false, a restart reads this table from the first row. */
    boolean canContinue();

    /** Starts after the first {@code done} rows. The last of these rows has the key {@code lastKey}. */
    RowStream rows(long done, List<String> lastKey) throws ConnectorException;
}
