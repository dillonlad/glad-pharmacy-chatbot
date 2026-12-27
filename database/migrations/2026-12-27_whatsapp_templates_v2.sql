-- query_update_v2 and patient_question_v2 replace query_update and patient_question, which WhatsApp refuses to
-- send. The old rows stay, hidden from the dashboard. message_preview is Meta's approved wording, with names in
-- place of {{1}} and {{2}}: change it if the wording changes in AWS. whatsapp_client.py (NUMBERED_TEMPLATES) turns
-- the names back into numbers. Deploy that version of the API straight after running this.

INSERT INTO whatsapp_templates (name, title, selectable, message_preview, description, params)
SELECT 'query_update_v2', title, 1, 'Hi {{user_name}}, we have an update to your previous query.\\n\\n{{response}},\\n\\nThanks', description, params
FROM whatsapp_templates
WHERE name = 'query_update';

INSERT INTO whatsapp_templates (name, title, selectable, message_preview, description, params)
SELECT 'patient_question_v2', title, 1, 'Hi {{user_name}},\\nWe need a bit more information to proceed.\\n{{question}}\\n\\nThanks', description, params
FROM whatsapp_templates
WHERE name = 'patient_question';

UPDATE whatsapp_templates
SET selectable = 0
WHERE name IN ('query_update', 'patient_question');
