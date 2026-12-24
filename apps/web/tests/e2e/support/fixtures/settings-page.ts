import type { Page } from '@playwright/test';
import { expect } from '@playwright/test';

export class SettingsPage {
  private readonly updateTeamSuccessMessage: string;

  constructor(
    public readonly page: Page,
    public readonly username: string
  ) {
    this.updateTeamSuccessMessage = 'Changes saved successfully.';
  }

  async isSettingsPageVisible() {
    await expect(
      this.page.getByRole('heading', { name: 'Team Settings' })
    ).toBeVisible();
  }

  async fillTeamName(teamName: string) {
    await this.page.locator('input[name="name"]').fill(teamName);
  }

  async isSaveButtonDisabled() {
    await expect(
      this.page.getByRole('button', { name: 'Save Changes' })
    ).toBeDisabled();
  }

  async isTeamNameLengthErrorVisible() {
    await expect(
      await this.page.getByText('Team name should have at most 50 characters')
    ).toBeVisible();
  }

  async isTeamSlugLengthErrorVisible() {
    await expect(
      await this.page.getByText('Slug should have at most 50 characters')
    ).toBeVisible();
  }

  async isDomainLengthErrorVisible() {
    await expect(
      await this.page.getByText('Domain should have at most 253 characters')
    ).toBeVisible();
  }

  async isDomainInvalidErrorVisible() {
    await expect(
      await this.page.getByText('Enter a domain name in the format example.com')
    ).toBeVisible();
  }

  async clickSaveButton() {
    await this.page.getByRole('button', { name: 'Save Changes' }).click();
  }

  async updateTeamName(newTeamName: string) {
    await this.fillTeamName(newTeamName);
    await this.clickSaveButton();
    await expect(
      this.page
        .getByRole('status')
        .and(this.page.getByText(this.updateTeamSuccessMessage))
    ).toBeVisible();
  }

  async fillTeamSlug(teamSlug: string) {
    await this.page.locator('input[name="slug"]').fill(teamSlug);
  }

  async updateTeamSlug(newTeamSlug: string) {
    await this.fillTeamSlug(newTeamSlug);
    await this.clickSaveButton();
    await expect(
      this.page
        .getByRole('status')
        .and(this.page.getByText(this.updateTeamSuccessMessage))
    ).toBeVisible();
  }

  async fillDomain(domain: string) {
    await this.page.locator('input[name="domain"]').fill(domain);
  }

  async updateDomain(domain: string) {
    await this.fillDomain(domain);
    await this.clickSaveButton();
    await expect(
      this.page
        .getByRole('status')
        .and(this.page.getByText(this.updateTeamSuccessMessage))
    ).toBeVisible();
  }

  async checkTeamName(teamName: string) {
    await expect(this.page.locator('input[name="name"]')).toHaveValue(teamName);
  }

  async checkTeamSlug(teamSlug: string) {
    await expect(this.page.locator('input[name="slug"]')).toHaveValue(teamSlug);
  }

  async checkDomain(domain: string) {
    await expect(this.page.locator('input[name="domain"]')).toHaveValue(domain);
  }

  async goto(teamSlug?: string) {
    await this.page.goto(`/teams/${teamSlug}/settings`);
    await this.page.waitForURL(`/teams/${teamSlug}/settings`);
  }
}
