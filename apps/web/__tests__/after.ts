// Closes the connections that a test file opened. Without this, Jest does not stop.
afterAll(async () => {
  const { closeLimits } = await import('@/lib/limits');
  await closeLimits();
  await (await (global as any).jackson)?.close();
});
