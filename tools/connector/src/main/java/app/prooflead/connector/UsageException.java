package app.prooflead.connector;

/** The command line is not correct. */
final class UsageException extends ConnectorException {
    private static final long serialVersionUID = 1L;

    UsageException(String message) {
        super(message);
    }
}
