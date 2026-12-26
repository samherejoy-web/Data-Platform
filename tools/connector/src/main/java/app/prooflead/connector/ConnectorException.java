package app.prooflead.connector;

/** An error with a message that the operator can see. The message never contains a password or a row value. */
class ConnectorException extends Exception {
    private static final long serialVersionUID = 1L;

    ConnectorException(String message) {
        super(message);
    }
}
