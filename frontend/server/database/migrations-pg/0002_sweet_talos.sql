CREATE TABLE "application_resources" (
	"name" text PRIMARY KEY NOT NULL,
	"kind" text NOT NULL,
	"version" integer NOT NULL,
	"content_hash" text NOT NULL,
	"payload_json" text NOT NULL,
	"updated_at" bigint NOT NULL,
	CONSTRAINT "application_resource_version_positive" CHECK ("application_resources"."version">0)
);
