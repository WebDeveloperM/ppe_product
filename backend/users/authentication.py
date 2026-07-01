from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed
from django.utils.timezone import now
from .models import CustomToken

class ExpiringTokenAuthentication(TokenAuthentication):
    model = CustomToken

    def authenticate_credentials(self, key):
        try:
            token = self.model.objects.get(key=key)
        except self.model.DoesNotExist:
            raise AuthenticationFailed('Invalid token')

        if token.is_expired():
            token.delete()
            raise AuthenticationFailed('Token expired')

        token.last_seen = now()
        token.save(update_fields=['last_seen'])

        return (token.user, token)
