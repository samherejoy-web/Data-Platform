import type { Page, Locator } from '@playwright/test';
import { expect } from '@playwright/test';
import { confirmEmail } from '../helper';
import { pageHeading, loggedInPath } from './consts';

export class LoginPage {
  private readonly emailBox: Locator;
  private readonly passwordBox: Locator;
  private readonly signInButton: Locator;
  private readonly welcomeBackHeading: Locator;
  private readonly createNewAccountButton: Locator;
  private readonly yourNameInput: Locator;
  private readonly yourEmailInput: Locator;
  private readonly yourPasswordInput: Locator;
  private readonly createAccountButton: Locator;
  private readonly successfullyCreatedText: Locator;
  private readonly logInUsingExistingButton: Locator;
  private readonly joinTeamButton: Locator;
  private readonly pageHeading: Locator;

  constructor(public readonly page: Page) {
    this.emailBox = this.page.getByPlaceholder('Email');
    this.passwordBox = this.page.getByPlaceholder('Password');
    this.signInButton = this.page.getByRole('button', { name: 'Sign in' });
    this.welcomeBackHeading = this.page.getByText('Welcome back', {
      exact: true,
    });
    this.createNewAccountButton = this.page.getByRole('button', {
      name: 'Create a new account',
    });
    this.yourNameInput = this.page.getByPlaceholder('Your Name');
    this.yourEmailInput = this.page.getByPlaceholder('Email');
    this.yourPasswordInput = this.page.getByPlaceholder('Password');
    this.createAccountButton = this.page.getByRole('button', {
      name: 'Create Account',
    });
    this.successfullyCreatedText = this.page.getByText(
      'You have successfully created'
    );
    this.logInUsingExistingButton = this.page.getByRole('button', {
      name: 'Log in using an existing',
    });
    this.joinTeamButton = this.page.getByRole('button', {
      name: 'Join the Team',
    });
    this.pageHeading = this.page.getByRole('heading', {
      name: pageHeading,
    });
  }

  async goto() {
    await this.page.goto('/auth/login');
    await this.page.waitForURL('/auth/login');
  }

  async loggedInCheck(teamSlug: string) {
    await this.page.waitForURL(`/teams/${teamSlug}/${loggedInPath}`);
    await expect(this.pageHeading).toBeVisible();
  }

  async credentialLogin(email: string, password: string) {
    await expect(this.welcomeBackHeading).toBeVisible();
    await this.emailBox.fill(email);
    await this.passwordBox.fill(password);
    await this.signInButton.click();
  }

  async logout(name: string) {
    await this.page.locator('button').filter({ hasText: name }).click();
    await this.page.getByRole('button', { name: 'Sign out' }).click();
    await expect(this.welcomeBackHeading).toBeVisible();
  }

  async gotoInviteLink(invitationLink: string, invitingCompany: string) {
    await this.page.goto(invitationLink);
    await this.page.waitForURL(invitationLink);

    await this.invitationAcceptPromptVisible(invitingCompany);
  }

  public async invitationAcceptPromptVisible(invitingCompany: string) {
    await expect(this.invitationMessage(invitingCompany)).toBeVisible();
  }

  private invitationMessage(invitingCompany: string): Locator {
    return this.page.getByRole('heading', {
      name: `${invitingCompany} is inviting you to`,
    });
  }

  public async acceptInvitation() {
    await this.joinTeamButton.click();
    await expect(this.pageHeading).toBeVisible();
  }

  async createNewAccountViaInvite(name: string, password: string) {
    await this.createNewAccountButton.click();
    await this.yourNameInput.fill(name);
    await this.yourPasswordInput.fill(password);
    await this.createAccountButton.click();
    await expect(this.successfullyCreatedText).toBeVisible();
  }

  async createNewAccountViaInviteLink(
    name: string,
    email: string,
    password: string,
    invitingCompany: string
  ) {
    await expect(this.invitationMessage(invitingCompany)).toBeVisible();

    await this.createNewAccountButton.click();
    await this.yourNameInput.fill(name);
    await this.yourEmailInput.fill(email);
    await this.yourPasswordInput.fill(password);
    await this.createAccountButton.click();
    await expect(this.successfullyCreatedText).toBeVisible();
    // An invitation by link does not show that the user owns the address.
    await confirmEmail(email);
  }

  async acceptInvitationWithExistingAccount(email: string, password: string) {
    await this.logInUsingExistingButton.click();
    await this.credentialLogin(email, password);
  }

  async invalidDomainErrorVisible(email: string) {
    await expect(
      this.page.getByText(
        `Your email address domain ${email.split('@')[1]} is not allowed`
      )
    ).toBeVisible();
  }
}
