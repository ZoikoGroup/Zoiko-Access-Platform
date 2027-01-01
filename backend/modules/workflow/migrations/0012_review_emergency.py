from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workflow', '0011_escalated_handoff'),
    ]

    operations = [
        migrations.AlterField(
            model_name='workitem',
            name='kind',
            field=models.CharField(choices=[('confirm_booking', 'Confirm an appointment'), ('decide_referral', 'Decide on a referral'), ('answer_message', 'Answer a patient message'), ('answer_data_request', 'Answer a data request'), ('settle_partner_op', 'Settle a partner operation'), ('tell_cancelled', 'Cancel it in the booking system'), ('contact_patient', 'Contact a patient another way'), ('follow_up_result', 'Find someone to follow up a reviewed result'), ('escalated_handoff', 'A handoff nobody has accepted yet'), ('review_emergency', 'Review an emergency access')], max_length=24),
        ),
    ]
