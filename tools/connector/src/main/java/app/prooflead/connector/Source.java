package app.prooflead.connector;

import java.util.List;

/** An open database. */
interface Source extends AutoCloseable {
    /** A text for this database. A restart uses old parts only if this text is the same. */
    String identity();

    List<SourceTable> tables();

    @Override
    void close() throws ConnectorException;
}
