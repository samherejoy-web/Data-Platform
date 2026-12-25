import { test as setup } from '@playwright/test';
import { JoinPage } from './fixtures';
import { team, user } from './helper';

setup('Sign up', async ({ page }) => {
  const joinPage = new JoinPage(page, user, team.name);
  await joinPage.goto();
  await joinPage.signUp();
});
