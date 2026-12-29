-- AlterTable
ALTER TABLE "TeamMember" ADD COLUMN "directoryUserId" TEXT;

-- CreateIndex
CREATE UNIQUE INDEX "TeamMember_teamId_directoryUserId_key" ON "TeamMember"("teamId", "directoryUserId");
