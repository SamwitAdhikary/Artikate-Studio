from django.db import models


class DeadLetterJob(models.Model):
    """A job that exhausted its retries. Kept in the DB (not just a log
    line) so it's queryable/actionable from the Django admin instead of
    grepping worker logs.
    """

    task_name = models.CharField(max_length=255)
    args = models.JSONField(default=list)
    kwargs = models.JSONField(default=dict)
    error = models.TextField()
    retries_attempted = models.PositiveIntegerField()
    failed_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.task_name} failed after {self.retries_attempted} retries"
