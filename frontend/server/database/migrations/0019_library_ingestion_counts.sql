ALTER TABLE `document_versions` ADD `evidence_count` integer DEFAULT 0 NOT NULL;
--> statement-breakpoint
ALTER TABLE `document_versions` ADD `section_count` integer DEFAULT 0 NOT NULL;
