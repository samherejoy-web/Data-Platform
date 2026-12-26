package app.prooflead.connector;

/** The rows of one table, in a fixed sequence. */
interface RowStream extends AutoCloseable {
    /** Gives null after the last row. */
    SourceRow next() throws ConnectorException;

    @Override
    void close() throws ConnectorException;
}
