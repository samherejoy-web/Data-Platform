export function useCustomSignOut() {
  const signOut = async () => {
    try {
      const response = await fetch('/api/auth/custom-signout', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
      });

      if (!response.ok) {
        throw new Error('Signout failed');
      }

      // A full page load clears the session in the browser. Without it, the login page
      // still sees the old session and sends the user to the dashboard again and again.
      window.location.assign('/auth/login');
    } catch (error) {
      console.error('Error during sign out:', error);
    }
  };

  return signOut;
}
