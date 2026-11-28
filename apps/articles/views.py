from django.db import transaction
from django.db.models import Count, Q
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.response import Response

from apps.users.permissions import CanEditArticle, CanUpdateArticle, IsAdminRole, IsAuthorOrEditorRole, IsAuthorRole, _is_admin

from .filters import ArticleFilter
from .models import Article, ArticleVersion, Category, Comment, InlineImage, Like, Notification
from .serializers import (
    ArticleDetailSerializer,
    ArticleListSerializer,
    ArticleVersionSerializer,
    ArticleWriteSerializer,
    CategorySerializer,
    CommentCreateSerializer,
    CommentEditSerializer,
    CommentSerializer,
    NotificationSerializer,
    InlineImageListSerializer,
    InlineImageSerializer,
)


class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            return [IsAuthenticatedOrReadOnly()]
        return [IsAdminRole()]


class ArticleViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticatedOrReadOnly]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_class = ArticleFilter
    search_fields = ['title', 'body', 'author__username']
    ordering_fields = ['created_at', 'updated_at', 'title']
    ordering = ['-created_at']

    def get_queryset(self):
        user = self.request.user
        qs = Article.objects.select_related(
            'author', 'review_assignment__reviewer'
        ).prefetch_related('categories', 'review_history__editor').annotate(
            like_count_ann=Count('likes', distinct=True),
            comment_count_ann=Count(
                'comments', filter=Q(comments__is_deleted=False), distinct=True
            ),
        )
        if not user.is_authenticated:
            return qs.filter(status=Article.PUBLISHED)
        if user.is_editor or user.is_staff:
            return qs.all()
        if user.is_author:
            return qs.filter(Q(author=user) | Q(status=Article.PUBLISHED))
        return qs.filter(status=Article.PUBLISHED)

    def get_serializer_class(self):
        if self.action in ('create', 'update', 'partial_update'):
            return ArticleWriteSerializer
        if self.action == 'retrieve':
            return ArticleDetailSerializer
        return ArticleListSerializer

    def get_permissions(self):
        if self.action == 'create':
            return [IsAuthenticated(), IsAuthorRole()]
        if self.action in ('update', 'partial_update'):
            return [IsAuthenticated(), CanUpdateArticle()]
        if self.action == 'destroy':
            return [IsAuthenticated(), CanEditArticle()]
        if self.action in ('submit', 'save_and_submit'):
            return [IsAuthenticated(), CanEditArticle()]
        if self.action == 'versions':
            return [IsAuthenticated()]
        if self.action == 'upload_image':
            return [IsAuthenticated(), IsAuthorOrEditorRole()]
        return super().get_permissions()

    def perform_update(self, serializer):
        article = self.get_object()
        user = self.request.user
        new_body = serializer.validated_data.get('body')

        with transaction.atomic():
            # Snapshot current body if editor is changing it
            if user.is_editor and new_body and new_body != article.body:
                ArticleVersion.objects.create(
                    article=article,
                    body=article.body,
                    edited_by=user,
                )
            serializer.save()

    @action(detail=True, methods=['post'])
    def submit(self, request, pk=None):
        article = self.get_object()
        if article.status not in (Article.DRAFT, Article.NEEDS_REVISION):
            return Response(
                {'detail': 'Only DRAFT or NEEDS_REVISION articles can be submitted.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        article.status = Article.IN_REVIEW
        article.save(update_fields=['status', 'updated_at'])
        return Response(ArticleDetailSerializer(article).data)

    @action(detail=True, methods=['post'], url_path='save-and-submit')
    def save_and_submit(self, request, pk=None):
        """Atomically update body/title then submit for review."""
        article = self.get_object()
        if not article.can_edit(request.user):
            return Response({'detail': 'Cannot edit this article.'}, status=status.HTTP_403_FORBIDDEN)
        serializer = ArticleWriteSerializer(article, data=request.data, partial=True, context={'request': request})
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            serializer.save()
            article.refresh_from_db()
            article.status = Article.IN_REVIEW
            article.save(update_fields=['status', 'updated_at'])
        return Response(ArticleDetailSerializer(article).data)

    @action(detail=True, methods=['get'])
    def versions(self, request, pk=None):
        article = self.get_object()
        user = request.user
        if not (user.is_editor or user.is_staff or article.author == user):
            return Response(
                {'detail': 'Not permitted.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        versions = article.versions.all()
        return Response(ArticleVersionSerializer(versions, many=True).data)

    @action(detail=True, methods=['patch'], url_path='cover-image')
    def set_cover_image(self, request, pk=None):
        """Update cover_image on any article. Allowed for author (any status) or admin."""
        article = self.get_object()
        user = request.user
        if not (user.is_authenticated and (_is_admin(user) or article.author == user)):
            return Response({'detail': 'Not permitted.'}, status=status.HTTP_403_FORBIDDEN)
        url = request.data.get('cover_image', '')
        article.cover_image = url
        article.save(update_fields=['cover_image', 'updated_at'])
        return Response({'cover_image': article.cover_image})

    @action(detail=False, methods=['post'], url_path='upload-image')
    def upload_image(self, request):
        serializer = InlineImageSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        return Response(
            {'id': instance.id, 'url': request.build_absolute_uri(instance.image.url)},
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=['get'], url_path='images', permission_classes=[IsAuthenticated, IsAuthorOrEditorRole])
    def list_images(self, request):
        images = InlineImage.objects.select_related('uploaded_by').order_by('-created_at')
        serializer = InlineImageListSerializer(images, many=True, context={'request': request})
        return Response(serializer.data)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated])
    def like(self, request, pk=None):
        article = self.get_object()
        like, created = Like.objects.get_or_create(user=request.user, article=article)
        if not created:
            like.delete()
            liked = False
        else:
            liked = True
        return Response({'liked': liked, 'count': article.likes.count()})

    @action(detail=True, methods=['get', 'post'], url_path='comments')
    def comments(self, request, pk=None):
        article = self.get_object()
        if request.method == 'GET':
            top_level = (
                article.comments
                .filter(parent=None)
                .select_related('user')
                .prefetch_related('replies__user')
            )
            return Response(CommentSerializer(top_level, many=True).data)

        if not request.user.is_authenticated:
            return Response({'detail': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

        serializer = CommentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        parent = serializer.validated_data.get('parent')
        if parent and parent.article_id != article.pk:
            return Response({'detail': 'Parent comment belongs to a different article.'}, status=status.HTTP_400_BAD_REQUEST)
        comment = serializer.save(user=request.user, article=article)
        full = Comment.objects.select_related('user').prefetch_related('replies__user').get(pk=comment.pk)
        return Response(CommentSerializer(full).data, status=status.HTTP_201_CREATED)


class CommentViewSet(mixins.DestroyModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    queryset = Comment.objects.all()
    serializer_class = CommentSerializer
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        if self.action in ('update', 'partial_update'):
            return CommentEditSerializer
        return CommentSerializer

    def perform_update(self, serializer):
        instance = serializer.instance
        if instance.user != self.request.user:
            raise PermissionDenied('Cannot edit this comment.')
        if instance.is_deleted:
            raise PermissionDenied('Cannot edit a deleted comment.')
        serializer.save()

    def perform_destroy(self, instance):
        user = self.request.user
        is_admin = getattr(user, 'is_site_admin', False) or user.is_staff
        if instance.user != user and not is_admin:
            raise PermissionDenied('Cannot delete this comment.')
        instance.is_deleted = True
        instance.body = ''
        instance.save(update_fields=['is_deleted', 'body'])


class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user).select_related('article')

    @action(detail=True, methods=['post'])
    def read(self, request, pk=None):
        notif = self.get_object()
        if notif.user != request.user:
            raise PermissionDenied()
        notif.read = True
        notif.save(update_fields=['read'])
        return Response({'ok': True})

    @action(detail=False, methods=['post'], url_path='read-all')
    def read_all(self, request):
        self.get_queryset().filter(read=False).update(read=True)
        return Response({'ok': True})

    @action(detail=False, methods=['get'], url_path='unread-count')
    def unread_count(self, request):
        count = self.get_queryset().filter(read=False).count()
        return Response({'count': count})
