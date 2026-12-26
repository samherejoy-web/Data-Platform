interface Smtp {
  host?: string;
  port: number;
  user?: string;
  password?: string;
}

// Port 465 uses TLS from the first byte. Other ports start without TLS and then change to it.
// With a login, a server that offers no TLS is an error, because the password would be readable.
export const smtpOptions = ({ host, port, user, password }: Smtp) => ({
  host,
  port,
  secure: port === 465,
  requireTLS: Boolean(user),
  auth: user ? { user, pass: password } : undefined,
});
