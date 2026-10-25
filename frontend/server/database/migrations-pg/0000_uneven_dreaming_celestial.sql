CREATE TABLE "attachment_batches" (
	"id" text PRIMARY KEY NOT NULL,
	"owner_id" text NOT NULL,
	"scope" text NOT NULL,
	"chat_id" text,
	"topic_id" text,
	"file_count" integer DEFAULT 0 NOT NULL,
	"total_bytes" integer DEFAULT 0 NOT NULL,
	"expires_at" timestamp with time zone,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "attachments" (
	"id" text PRIMARY KEY NOT NULL,
	"batch_id" text NOT NULL,
	"owner_id" text NOT NULL,
	"scope" text NOT NULL,
	"chat_id" text,
	"topic_id" text,
	"filename" text NOT NULL,
	"mime_type" text NOT NULL,
	"size_bytes" integer NOT NULL,
	"sha256" text NOT NULL,
	"status" text NOT NULL,
	"vision_status" text DEFAULT 'not_requested' NOT NULL,
	"evidence_version" integer DEFAULT 1 NOT NULL,
	"error_code" text DEFAULT '' NOT NULL,
	"expires_at" timestamp with time zone,
	"deleted_at" timestamp with time zone,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "audit_logs" (
	"id" text PRIMARY KEY NOT NULL,
	"user_id" text,
	"action" text NOT NULL,
	"resource_type" text NOT NULL,
	"resource_id" text,
	"detail" jsonb,
	"ip" text,
	"user_agent" text,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "chats" (
	"id" text PRIMARY KEY NOT NULL,
	"title" text,
	"user_id" text NOT NULL,
	"visibility" text DEFAULT 'private' NOT NULL,
	"history_revision" integer DEFAULT 1 NOT NULL,
	"next_message_sequence" integer DEFAULT 1 NOT NULL,
	"evidence_provenance" jsonb,
	"topic_id" text,
	"weight_mode" text DEFAULT 'fast' NOT NULL,
	"is_branch" boolean DEFAULT false NOT NULL,
	"parent_chat_id" text,
	"parent_message_id" text,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "departments" (
	"id" text PRIMARY KEY NOT NULL,
	"name" text NOT NULL,
	"parent_id" text,
	"created_at" timestamp with time zone NOT NULL,
	CONSTRAINT "departments_name_unique" UNIQUE("name")
);
--> statement-breakpoint
CREATE TABLE "document_versions" (
	"id" text PRIMARY KEY NOT NULL,
	"document_id" text NOT NULL,
	"content_hash" text NOT NULL,
	"storage_ref" text NOT NULL,
	"file_size" integer NOT NULL,
	"version_number" integer NOT NULL,
	"status" text NOT NULL,
	"error_code" text DEFAULT '' NOT NULL,
	"error_message" text DEFAULT '' NOT NULL,
	"created_at" timestamp with time zone NOT NULL,
	"updated_at" timestamp with time zone NOT NULL,
	"indexed_at" timestamp with time zone
);
--> statement-breakpoint
CREATE TABLE "file_permissions" (
	"id" text PRIMARY KEY NOT NULL,
	"file_id" text NOT NULL,
	"grant_type" text NOT NULL,
	"grant_id" text,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "files" (
	"id" text PRIMARY KEY NOT NULL,
	"user_id" text NOT NULL,
	"name" text NOT NULL,
	"original_name" text NOT NULL,
	"mime_type" text NOT NULL,
	"size" integer NOT NULL,
	"storage_path" text NOT NULL,
	"visibility" text DEFAULT 'private' NOT NULL,
	"doc_id" text,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "knowledge_bases" (
	"id" text PRIMARY KEY NOT NULL,
	"name" text DEFAULT 'My Library' NOT NULL,
	"scope_type" text NOT NULL,
	"owner_user_id" text,
	"workspace_id" text,
	"created_at" timestamp with time zone NOT NULL,
	"updated_at" timestamp with time zone NOT NULL,
	"deleted_at" timestamp with time zone
);
--> statement-breakpoint
CREATE TABLE "library_cleanup_jobs" (
	"id" text PRIMARY KEY NOT NULL,
	"action" text NOT NULL,
	"document_id" text NOT NULL,
	"version_id" text,
	"remote_object_id" text NOT NULL,
	"owner_user_id" text NOT NULL,
	"knowledge_base_id" text NOT NULL,
	"idempotency_key" text NOT NULL,
	"status" text DEFAULT 'pending' NOT NULL,
	"attempt_count" integer DEFAULT 0 NOT NULL,
	"max_attempts" integer DEFAULT 10 NOT NULL,
	"next_attempt_at" timestamp with time zone NOT NULL,
	"claim_token" text,
	"claimed_at" timestamp with time zone,
	"lease_expires_at" timestamp with time zone,
	"last_error_code" text DEFAULT '' NOT NULL,
	"last_error_message" text DEFAULT '' NOT NULL,
	"created_at" timestamp with time zone NOT NULL,
	"updated_at" timestamp with time zone NOT NULL,
	"completed_at" timestamp with time zone
);
--> statement-breakpoint
CREATE TABLE "library_documents" (
	"id" text PRIMARY KEY NOT NULL,
	"knowledge_base_id" text NOT NULL,
	"owner_user_id" text NOT NULL,
	"workspace_id" text,
	"source_scope" text NOT NULL,
	"source_type" text DEFAULT 'upload' NOT NULL,
	"filename" text NOT NULL,
	"display_name" text NOT NULL,
	"mime_type" text NOT NULL,
	"doc_type" text NOT NULL,
	"active_version_id" text,
	"desired_version_id" text,
	"latest_version_number" integer DEFAULT 0 NOT NULL,
	"created_at" timestamp with time zone NOT NULL,
	"updated_at" timestamp with time zone NOT NULL,
	"deleted_at" timestamp with time zone
);
--> statement-breakpoint
CREATE TABLE "memory_snapshots" (
	"id" text PRIMARY KEY NOT NULL,
	"user_id" text NOT NULL,
	"chat_id" text NOT NULL,
	"history_revision" integer NOT NULL,
	"version" integer NOT NULL,
	"covered_from_sequence" integer NOT NULL,
	"covered_to_sequence" integer NOT NULL,
	"covered_from_message_id" text NOT NULL,
	"covered_to_message_id" text NOT NULL,
	"summary" text NOT NULL,
	"evidence_provenance" jsonb,
	"status" text NOT NULL,
	"archived_at" timestamp with time zone,
	"created_at" timestamp with time zone NOT NULL,
	CONSTRAINT "memory_snapshots_status_check" CHECK ("memory_snapshots"."status" IN ('ACTIVE', 'ARCHIVED'))
);
--> statement-breakpoint
CREATE TABLE "message_attachments" (
	"message_id" text NOT NULL,
	"attachment_id" text NOT NULL,
	"evidence_version" integer NOT NULL,
	"created_at" timestamp with time zone NOT NULL,
	CONSTRAINT "message_attachments_message_id_attachment_id_pk" PRIMARY KEY("message_id","attachment_id")
);
--> statement-breakpoint
CREATE TABLE "message_feedbacks" (
	"id" text PRIMARY KEY NOT NULL,
	"chat_id" text NOT NULL,
	"message_id" text NOT NULL,
	"is_favorite" boolean DEFAULT false NOT NULL,
	"suggestion_text" text,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "messages" (
	"id" text PRIMARY KEY NOT NULL,
	"chat_id" text NOT NULL,
	"role" text NOT NULL,
	"parts" jsonb,
	"sequence" integer NOT NULL,
	"history_revision" integer DEFAULT 1 NOT NULL,
	"request_id" text,
	"is_favorite" boolean DEFAULT false NOT NULL,
	"suggestion_text" text,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "topic_documents" (
	"id" text PRIMARY KEY NOT NULL,
	"topic_id" text NOT NULL,
	"doc_id" text NOT NULL,
	"title" text NOT NULL,
	"source_url" text,
	"snippet" text,
	"recall_count" integer DEFAULT 1 NOT NULL,
	"last_recalled_at" timestamp with time zone NOT NULL,
	"score" integer,
	"is_removed" boolean DEFAULT false NOT NULL,
	"is_user_uploaded" boolean DEFAULT false NOT NULL,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "topic_members" (
	"topic_id" text NOT NULL,
	"user_id" text NOT NULL,
	"role" text NOT NULL,
	"created_at" timestamp with time zone NOT NULL,
	CONSTRAINT "topic_members_topic_id_user_id_pk" PRIMARY KEY("topic_id","user_id")
);
--> statement-breakpoint
CREATE TABLE "topics" (
	"id" text PRIMARY KEY NOT NULL,
	"title" text NOT NULL,
	"main_chat_id" text NOT NULL,
	"soul_content" text DEFAULT '' NOT NULL,
	"evidence_provenance" jsonb,
	"description" text,
	"tags" jsonb,
	"status" text DEFAULT 'ready' NOT NULL,
	"consecutive_no_new_docs_count" integer DEFAULT 0 NOT NULL,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "user_departments" (
	"user_id" text NOT NULL,
	"department_id" text NOT NULL,
	CONSTRAINT "user_departments_user_id_department_id_pk" PRIMARY KEY("user_id","department_id")
);
--> statement-breakpoint
CREATE TABLE "user_settings" (
	"id" text PRIMARY KEY NOT NULL,
	"user_id" text NOT NULL,
	"theme" text DEFAULT 'system' NOT NULL,
	"primary_color" text DEFAULT 'blue' NOT NULL,
	"neutral_color" text DEFAULT 'zinc' NOT NULL,
	"language" text DEFAULT 'zh-CN' NOT NULL,
	"notifications_enabled" boolean DEFAULT true NOT NULL,
	"auto_save_chats" boolean DEFAULT true NOT NULL,
	"font_size" text DEFAULT 'medium' NOT NULL,
	"updated_at" timestamp with time zone NOT NULL,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "users" (
	"id" text PRIMARY KEY NOT NULL,
	"email" text NOT NULL,
	"name" text NOT NULL,
	"avatar" text NOT NULL,
	"username" text NOT NULL,
	"provider" text NOT NULL,
	"provider_id" text NOT NULL,
	"role" text DEFAULT 'user' NOT NULL,
	"sso_id" text,
	"disabled" boolean DEFAULT false NOT NULL,
	"created_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "votes" (
	"chat_id" text NOT NULL,
	"message_id" text NOT NULL,
	"is_upvoted" boolean NOT NULL,
	CONSTRAINT "votes_chat_id_message_id_pk" PRIMARY KEY("chat_id","message_id")
);
--> statement-breakpoint
ALTER TABLE "attachment_batches" ADD CONSTRAINT "attachment_batches_chat_id_chats_id_fk" FOREIGN KEY ("chat_id") REFERENCES "public"."chats"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "attachment_batches" ADD CONSTRAINT "attachment_batches_topic_id_topics_id_fk" FOREIGN KEY ("topic_id") REFERENCES "public"."topics"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "attachments" ADD CONSTRAINT "attachments_batch_id_attachment_batches_id_fk" FOREIGN KEY ("batch_id") REFERENCES "public"."attachment_batches"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "attachments" ADD CONSTRAINT "attachments_chat_id_chats_id_fk" FOREIGN KEY ("chat_id") REFERENCES "public"."chats"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "attachments" ADD CONSTRAINT "attachments_topic_id_topics_id_fk" FOREIGN KEY ("topic_id") REFERENCES "public"."topics"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "chats" ADD CONSTRAINT "chats_topic_id_topics_id_fk" FOREIGN KEY ("topic_id") REFERENCES "public"."topics"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "document_versions" ADD CONSTRAINT "document_versions_document_id_library_documents_id_fk" FOREIGN KEY ("document_id") REFERENCES "public"."library_documents"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "file_permissions" ADD CONSTRAINT "file_permissions_file_id_files_id_fk" FOREIGN KEY ("file_id") REFERENCES "public"."files"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "files" ADD CONSTRAINT "files_user_id_users_id_fk" FOREIGN KEY ("user_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "library_documents" ADD CONSTRAINT "library_documents_knowledge_base_id_knowledge_bases_id_fk" FOREIGN KEY ("knowledge_base_id") REFERENCES "public"."knowledge_bases"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "memory_snapshots" ADD CONSTRAINT "memory_snapshots_chat_id_chats_id_fk" FOREIGN KEY ("chat_id") REFERENCES "public"."chats"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "message_attachments" ADD CONSTRAINT "message_attachments_message_id_messages_id_fk" FOREIGN KEY ("message_id") REFERENCES "public"."messages"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "message_attachments" ADD CONSTRAINT "message_attachments_attachment_id_attachments_id_fk" FOREIGN KEY ("attachment_id") REFERENCES "public"."attachments"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "message_feedbacks" ADD CONSTRAINT "message_feedbacks_chat_id_chats_id_fk" FOREIGN KEY ("chat_id") REFERENCES "public"."chats"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "message_feedbacks" ADD CONSTRAINT "message_feedbacks_message_id_messages_id_fk" FOREIGN KEY ("message_id") REFERENCES "public"."messages"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "messages" ADD CONSTRAINT "messages_chat_id_chats_id_fk" FOREIGN KEY ("chat_id") REFERENCES "public"."chats"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "topic_documents" ADD CONSTRAINT "topic_documents_topic_id_topics_id_fk" FOREIGN KEY ("topic_id") REFERENCES "public"."topics"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "topic_members" ADD CONSTRAINT "topic_members_topic_id_topics_id_fk" FOREIGN KEY ("topic_id") REFERENCES "public"."topics"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "user_departments" ADD CONSTRAINT "user_departments_user_id_users_id_fk" FOREIGN KEY ("user_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "user_departments" ADD CONSTRAINT "user_departments_department_id_departments_id_fk" FOREIGN KEY ("department_id") REFERENCES "public"."departments"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "user_settings" ADD CONSTRAINT "user_settings_user_id_users_id_fk" FOREIGN KEY ("user_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "votes" ADD CONSTRAINT "votes_chat_id_chats_id_fk" FOREIGN KEY ("chat_id") REFERENCES "public"."chats"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "votes" ADD CONSTRAINT "votes_message_id_messages_id_fk" FOREIGN KEY ("message_id") REFERENCES "public"."messages"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
CREATE INDEX "attachment_batches_owner_idx" ON "attachment_batches" USING btree ("owner_id");--> statement-breakpoint
CREATE INDEX "attachments_owner_idx" ON "attachments" USING btree ("owner_id");--> statement-breakpoint
CREATE INDEX "attachments_topic_idx" ON "attachments" USING btree ("topic_id");--> statement-breakpoint
CREATE INDEX "attachments_expiry_idx" ON "attachments" USING btree ("expires_at");--> statement-breakpoint
CREATE INDEX "audit_logs_user_id_idx" ON "audit_logs" USING btree ("user_id");--> statement-breakpoint
CREATE INDEX "audit_logs_action_idx" ON "audit_logs" USING btree ("action");--> statement-breakpoint
CREATE INDEX "audit_logs_created_at_idx" ON "audit_logs" USING btree ("created_at");--> statement-breakpoint
CREATE INDEX "chats_user_id_idx" ON "chats" USING btree ("user_id");--> statement-breakpoint
CREATE INDEX "departments_parent_id_idx" ON "departments" USING btree ("parent_id");--> statement-breakpoint
CREATE INDEX "document_versions_document_idx" ON "document_versions" USING btree ("document_id","created_at");--> statement-breakpoint
CREATE UNIQUE INDEX "document_versions_number_idx" ON "document_versions" USING btree ("document_id","version_number");--> statement-breakpoint
CREATE UNIQUE INDEX "document_versions_identity_idx" ON "document_versions" USING btree ("document_id","content_hash");--> statement-breakpoint
CREATE INDEX "file_permissions_file_idx" ON "file_permissions" USING btree ("file_id");--> statement-breakpoint
CREATE INDEX "file_permissions_grant_idx" ON "file_permissions" USING btree ("grant_type","grant_id");--> statement-breakpoint
CREATE INDEX "files_user_id_idx" ON "files" USING btree ("user_id");--> statement-breakpoint
CREATE INDEX "files_visibility_idx" ON "files" USING btree ("visibility");--> statement-breakpoint
CREATE UNIQUE INDEX "files_doc_id_idx" ON "files" USING btree ("doc_id");--> statement-breakpoint
CREATE INDEX "knowledge_bases_owner_idx" ON "knowledge_bases" USING btree ("owner_user_id","scope_type");--> statement-breakpoint
CREATE UNIQUE INDEX "library_cleanup_jobs_idempotency_idx" ON "library_cleanup_jobs" USING btree ("idempotency_key");--> statement-breakpoint
CREATE INDEX "library_cleanup_jobs_claim_idx" ON "library_cleanup_jobs" USING btree ("status","next_attempt_at","lease_expires_at");--> statement-breakpoint
CREATE INDEX "library_cleanup_jobs_document_idx" ON "library_cleanup_jobs" USING btree ("document_id");--> statement-breakpoint
CREATE INDEX "library_documents_owner_idx" ON "library_documents" USING btree ("owner_user_id","deleted_at");--> statement-breakpoint
CREATE INDEX "library_documents_kb_idx" ON "library_documents" USING btree ("knowledge_base_id","deleted_at");--> statement-breakpoint
CREATE UNIQUE INDEX "memory_snapshots_chat_revision_version_idx" ON "memory_snapshots" USING btree ("chat_id","history_revision","version");--> statement-breakpoint
CREATE UNIQUE INDEX "memory_snapshots_one_active_per_chat_revision_idx" ON "memory_snapshots" USING btree ("chat_id","history_revision") WHERE "memory_snapshots"."status" = 'ACTIVE';--> statement-breakpoint
CREATE INDEX "memory_snapshots_chat_revision_status_covered_to_idx" ON "memory_snapshots" USING btree ("chat_id","history_revision","status","covered_to_sequence");--> statement-breakpoint
CREATE INDEX "message_attachments_attachment_idx" ON "message_attachments" USING btree ("attachment_id");--> statement-breakpoint
CREATE INDEX "msg_feedbacks_chat_id_idx" ON "message_feedbacks" USING btree ("chat_id");--> statement-breakpoint
CREATE INDEX "msg_feedbacks_msg_id_idx" ON "message_feedbacks" USING btree ("message_id");--> statement-breakpoint
CREATE INDEX "messages_chat_id_idx" ON "messages" USING btree ("chat_id");--> statement-breakpoint
CREATE UNIQUE INDEX "messages_chat_sequence_idx" ON "messages" USING btree ("chat_id","sequence");--> statement-breakpoint
CREATE UNIQUE INDEX "messages_chat_request_role_idx" ON "messages" USING btree ("chat_id","request_id","role") WHERE "messages"."request_id" IS NOT NULL;--> statement-breakpoint
CREATE INDEX "topic_docs_topic_id_idx" ON "topic_documents" USING btree ("topic_id");--> statement-breakpoint
CREATE UNIQUE INDEX "topic_doc_idx" ON "topic_documents" USING btree ("topic_id","doc_id");--> statement-breakpoint
CREATE INDEX "topic_members_user_idx" ON "topic_members" USING btree ("user_id");--> statement-breakpoint
CREATE INDEX "user_departments_user_idx" ON "user_departments" USING btree ("user_id");--> statement-breakpoint
CREATE INDEX "user_departments_dept_idx" ON "user_departments" USING btree ("department_id");--> statement-breakpoint
CREATE UNIQUE INDEX "user_settings_user_id_idx" ON "user_settings" USING btree ("user_id");--> statement-breakpoint
CREATE UNIQUE INDEX "users_provider_id_idx" ON "users" USING btree ("provider","provider_id");--> statement-breakpoint
CREATE UNIQUE INDEX "users_sso_id_idx" ON "users" USING btree ("sso_id");