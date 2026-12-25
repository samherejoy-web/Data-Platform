-- CreateTable
CREATE TABLE "TeamDomain" (
    "domain" TEXT NOT NULL,
    "teamId" TEXT NOT NULL,
    "confirmedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "confirmedBy" TEXT NOT NULL,

    CONSTRAINT "TeamDomain_pkey" PRIMARY KEY ("domain")
);

-- CreateIndex
CREATE INDEX "TeamDomain_teamId_idx" ON "TeamDomain"("teamId");

-- AddForeignKey
ALTER TABLE "TeamDomain" ADD CONSTRAINT "TeamDomain_teamId_fkey" FOREIGN KEY ("teamId") REFERENCES "Team"("id") ON DELETE CASCADE ON UPDATE CASCADE;
