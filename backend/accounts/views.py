import logging

from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.db import transaction
from django.middleware.csrf import get_token
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import login_limit
from .models import User
from .serializers import ChangePasswordSerializer, UserCreateSerializer, UserSerializer

logger = logging.getLogger('certiwatch.auth')
INVALID_LOGIN_MESSAGE = 'Invalid email or password.'


class CSRFView(APIView):
    """
    GET this to receive a csrftoken cookie. Not required before login
    (see LoginView) but useful to warm the cookie up before any later
    authenticated POST/PUT/PATCH/DELETE call.
    """

    permission_classes = [permissions.AllowAny]

    def get(self, request):
        return Response({'csrfToken': get_token(request)})


class LoginView(APIView):
    """
    DRF's APIView already exempts itself from Django's global CSRF
    middleware (see APIView.as_view(), which wraps the view in
    django.views.decorators.csrf.csrf_exempt). CSRF is instead enforced
    per-request by SessionAuthentication.enforce_csrf(), and only once a
    session already exists — so a fresh, logged-out visitor's first
    login attempt never needs a pre-fetched CSRF token. That's also the
    right security boundary: there's no existing session for a forged
    cross-site request to hijack until login succeeds.

    We call get_token() on success so a CSRF cookie is in place for
    every request made *after* login, which do need it.
    """

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = str(request.data.get('email', '') or '').strip().lower()
        password = str(request.data.get('password', '') or '')

        # Locked emails are refused without checking the password at all.
        minutes = login_limit.minutes_locked(email)
        if minutes:
            logger.warning('Login refused for %s: locked (%s min left)', email, minutes)
            return Response({'detail': login_limit.lockout_message(minutes)}, status=status.HTTP_429_TOO_MANY_REQUESTS)

        # Case-insensitive email lookup (UserManager.get_by_natural_key).
        # A wrong email and a wrong password get the same generic message.
        user = authenticate(request, username=email, password=password)
        if user is None:
            locked_for = login_limit.register_failure(email)
            if locked_for:
                logger.warning('Login locked for %s after too many failed attempts', email)
                return Response(
                    {'detail': login_limit.lockout_message(locked_for)},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            logger.info('Login failed for %s', email)
            return Response({'detail': INVALID_LOGIN_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED)

        login_limit.reset(email)
        login(request, user)
        get_token(request)  # seed the csrftoken cookie for subsequent requests
        logger.info('Login succeeded for %s', user.email)
        return Response(UserSerializer(user).data)


class LogoutView(APIView):
    def post(self, request):
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """
    View and update the CURRENTLY LOGGED-IN user's own account only.
    This is deliberately separate from Manage Users (UserListCreateView/
    UserDetailView), which manages *other* people's accounts — this view
    never takes a target user id, it only ever acts on request.user.
    """

    def get(self, request):
        return Response(UserSerializer(request.user).data)

    def patch(self, request):
        serializer = UserSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class ChangePasswordView(APIView):
    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)

        user = request.user
        user.set_password(serializer.validated_data['new_password'])
        user.save()

        # Without this, changing your own password invalidates your
        # CURRENT session too (Django ties session validity to a hash of
        # the password), logging you out immediately after a successful
        # change — surprising and unnecessary. This keeps the current
        # session valid against the new password.
        update_session_auth_hash(request, user)

        return Response({'detail': 'Password changed successfully.'})


class UserListCreateView(APIView):
    """
    Backs the "Manage Users" page. Any authenticated user can list,
    add, or delete accounts here — there's no role distinction in
    this app, consistent with everything else. This is also the ONLY
    way a new account gets created: there is no public signup endpoint
    anywhere, so access to CertiWatch is entirely gated by someone who's
    already logged in choosing to add another person here.

    (DRF's default IsAuthenticated permission, set globally in
    settings.REST_FRAMEWORK, already covers this — no anonymous access.)
    """

    def get(self, request):
        users = User.objects.all().order_by('name')
        return Response(UserSerializer(users, many=True).data)

    def post(self, request):
        serializer = UserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        logger.info('User created: %s (by %s)', user.email, request.user.email)
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


class UserDetailView(APIView):
    def delete(self, request, pk):
        """Permanently delete a user. Their renewal history entries keep
        existing with renewed_by = NULL (shown as "Deleted user"), and the
        same email can be added again later with a new password."""
        with transaction.atomic():
            try:
                user = User.objects.select_for_update().get(pk=pk)
            except User.DoesNotExist:
                return Response({'detail': 'User not found.'}, status=status.HTTP_404_NOT_FOUND)

            if User.objects.count() <= 1:
                return Response(
                    {'detail': "You can't delete the last remaining user."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if user.pk == request.user.pk:
                return Response(
                    {'detail': "You can't delete your own account while you're logged in as it."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            email = user.email
            user.delete()

        logger.info('User deleted: %s (by %s)', email, request.user.email)
        return Response(status=status.HTTP_204_NO_CONTENT)
