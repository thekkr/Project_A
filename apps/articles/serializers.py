import bleach
from bleach.css_sanitizer import CSSSanitizer
from rest_framework import serializers

from .models import Article, ArticleVersion, Category, Comment, InlineImage, Like, Notification

ALLOWED_TAGS = [
    'p', 'br', 'strong', 'em', 'u', 's',
    'h2', 'h3', 'h4',
    'ul', 'ol', 'li',
    'blockquote', 'pre', 'code',
    'a', 'img', 'figure', 'figcaption',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td',
    'div', 'iframe',
]


ALLOWED_IMAGE_TYPES = {'image/jpeg', 'image/png', 'image/gif', 'image/webp'}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB


import re as _re


_ALLOWED_IMG_STYLE_PROPS = {
    'width', 'float', 'display', 'margin', 'margin-left', 'margin-right',
}
_ALLOWED_FLOAT_VALUES = {'left', 'right', 'none'}
_ALLOWED_DISPLAY_VALUES = {'block', 'inline', 'inline-block', 'none'}
_LENGTH_RE = _re.compile(r'^[\d.]+(%|px|em|rem)$')
_MARGIN_RE = _re.compile(r'^([\d.]+(%|px|em|rem)|auto)$')


def _allow_style_props(value):
    for decl in value.split(';'):
        decl = decl.strip()
        if not decl:
            continue
        if ':' not in decl:
            return False
        prop, val = decl.split(':', 1)
        prop, val = prop.strip().lower(), val.strip().lower()
        if prop not in _ALLOWED_IMG_STYLE_PROPS:
            return False
        if prop == 'float' and val not in _ALLOWED_FLOAT_VALUES:
            return False
        if prop == 'display' and val not in _ALLOWED_DISPLAY_VALUES:
            return False
        if prop == 'width' and not _LENGTH_RE.match(val):
            return False
        if prop in ('margin', 'margin-left', 'margin-right'):
            parts = val.split()
            if not all(_MARGIN_RE.match(p) for p in parts):
                return False
    return True


def _allow_img_attributes(tag, name, value):
    if tag == 'figure':
        if name == 'data-align':
            return True
        if name == 'style':
            return _allow_style_props(value)
        return False
    if tag == 'figcaption':
        return False
    if tag == 'img':
        if name in ('src', 'alt', 'width', 'height', 'data-align'):
            return True
        if name == 'style':
            return _allow_style_props(value)
        return False
    if tag == 'a' and name in ('href', 'title', 'rel'):
        return True
    if tag in ('th', 'td') and name in ('colspan', 'rowspan', 'colwidth'):
        return True
    if tag == 'iframe':
        if name in ('width', 'height', 'frameborder', 'allowfullscreen', 'allow', 'referrerpolicy'):
            return True
        if name == 'src':
            return value.startswith('https://www.youtube-nocookie.com/') or value.startswith('https://www.youtube.com/')
    if tag == 'div' and name in ('class', 'style', 'data-youtube-video'):
        return True
    return False


_CSS_SANITIZER = CSSSanitizer(
    allowed_css_properties=['float', 'width', 'display', 'margin', 'margin-left', 'margin-right']
)

def sanitize_html(value: str) -> str:
    return bleach.clean(
        value,
        tags=ALLOWED_TAGS,
        attributes=_allow_img_attributes,
        css_sanitizer=_CSS_SANITIZER,
        strip=True,
    )


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ('id', 'name', 'slug')
        read_only_fields = ('slug',)


class ArticleVersionSerializer(serializers.ModelSerializer):
    edited_by = serializers.StringRelatedField()

    class Meta:
        model = ArticleVersion
        fields = ('id', 'body', 'edited_by', 'created_at')
        read_only_fields = fields


def _reading_time(body: str) -> int:
    import re
    text = re.sub(r'<[^>]+>', '', body or '')
    words = len(text.split())
    return max(1, round(words / 200))


class ArticleListSerializer(serializers.ModelSerializer):
    author = serializers.StringRelatedField()
    author_username = serializers.CharField(source='author.username', read_only=True)
    categories = CategorySerializer(many=True, read_only=True)
    reviewer = serializers.SerializerMethodField()
    revision_round = serializers.SerializerMethodField()
    like_count = serializers.SerializerMethodField()
    comment_count = serializers.SerializerMethodField()
    reading_time = serializers.SerializerMethodField()

    class Meta:
        model = Article
        fields = ('id', 'title', 'author', 'author_username', 'categories', 'status', 'featured_image', 'cover_image', 'created_at', 'reviewer', 'revision_round', 'like_count', 'comment_count', 'reading_time')
        read_only_fields = fields

    def get_reviewer(self, obj):
        try:
            return str(obj.review_assignment.reviewer)
        except Exception:
            return None

    def get_revision_round(self, obj):
        return obj.review_history.filter(decision='NEEDS_REVISION').count()

    def get_like_count(self, obj):
        if hasattr(obj, 'like_count_ann'):
            return obj.like_count_ann
        return obj.likes.count()

    def get_comment_count(self, obj):
        if hasattr(obj, 'comment_count_ann'):
            return obj.comment_count_ann
        return obj.comments.filter(is_deleted=False).count()

    def get_reading_time(self, obj):
        return _reading_time(obj.body)


class ReviewHistorySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    editor = serializers.StringRelatedField()
    decision = serializers.CharField()
    comment = serializers.CharField()
    created_at = serializers.DateTimeField()


class ArticleDetailSerializer(serializers.ModelSerializer):
    author = serializers.StringRelatedField()
    author_username = serializers.CharField(source='author.username', read_only=True)
    categories = CategorySerializer(many=True, read_only=True)
    versions = ArticleVersionSerializer(many=True, read_only=True)
    review_history = ReviewHistorySerializer(many=True, read_only=True)
    like_count = serializers.SerializerMethodField()
    is_liked = serializers.SerializerMethodField()
    comment_count = serializers.SerializerMethodField()
    reading_time = serializers.SerializerMethodField()

    class Meta:
        model = Article
        fields = (
            'id', 'title', 'body', 'featured_image', 'cover_image',
            'author', 'author_username', 'categories', 'status',
            'created_at', 'updated_at',
            'versions', 'sources', 'review_history',
            'like_count', 'is_liked', 'comment_count', 'reading_time',
        )
        read_only_fields = fields

    def get_like_count(self, obj):
        if hasattr(obj, 'like_count_ann'):
            return obj.like_count_ann
        return obj.likes.count()

    def get_is_liked(self, obj):
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            return obj.likes.filter(user=request.user).exists()
        return False

    def get_comment_count(self, obj):
        if hasattr(obj, 'comment_count_ann'):
            return obj.comment_count_ann
        return obj.comments.filter(is_deleted=False).count()

    def get_reading_time(self, obj):
        return _reading_time(obj.body)


class ArticleWriteSerializer(serializers.ModelSerializer):
    categories = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Category.objects.all(), required=False
    )

    class Meta:
        model = Article
        fields = ('id', 'title', 'body', 'featured_image', 'cover_image', 'categories', 'status', 'sources')
        read_only_fields = ('id', 'status')

    def validate_sources(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError('Sources must be a list.')
        for item in value:
            if not isinstance(item, dict):
                raise serializers.ValidationError('Each source must be an object.')
            if not item.get('url') or not item.get('title'):
                raise serializers.ValidationError('Each source requires url and title.')
            if len(item.get('url', '')) > 2000:
                raise serializers.ValidationError('Source URL too long.')
            if len(item.get('title', '')) > 500:
                raise serializers.ValidationError('Source title too long.')
        return value

    def validate_title(self, value):
        if len(value.strip()) < 3:
            raise serializers.ValidationError('Title must be at least 3 characters.')
        return value.strip()

    def validate_body(self, value):
        clean = sanitize_html(value)
        import re
        text_only = re.sub(r'<[^>]+>', '', clean).strip()
        if len(text_only) < 10:
            raise serializers.ValidationError('Body must contain at least 10 characters of text.')
        return clean

    def create(self, validated_data):
        categories = validated_data.pop('categories', [])
        validated_data['author'] = self.context['request'].user
        article = super().create(validated_data)
        article.categories.set(categories)
        return article

    def update(self, instance, validated_data):
        categories = validated_data.pop('categories', None)
        instance = super().update(instance, validated_data)
        if categories is not None:
            instance.categories.set(categories)
        return instance


class InlineImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = InlineImage
        fields = ('id', 'image')

    def validate_image(self, value):
        if value.size > MAX_IMAGE_BYTES:
            raise serializers.ValidationError('Image exceeds 5 MB limit.')
        try:
            from PIL import Image
            import io
            img = Image.open(io.BytesIO(value.read()))
            img.verify()
            value.seek(0)
            if img.format.lower() not in {'jpeg', 'png', 'gif', 'webp'}:
                raise serializers.ValidationError('Unsupported image format. Allowed: jpeg, png, gif, webp.')
        except serializers.ValidationError:
            raise
        except Exception:
            raise serializers.ValidationError('Invalid image file.')
        return value

    def create(self, validated_data):
        validated_data['uploaded_by'] = self.context['request'].user
        return super().create(validated_data)


class ReplySerializer(serializers.ModelSerializer):
    user = serializers.StringRelatedField()

    class Meta:
        model = Comment
        fields = ('id', 'user', 'body', 'is_deleted', 'created_at')
        read_only_fields = fields


class CommentSerializer(serializers.ModelSerializer):
    user = serializers.StringRelatedField()
    replies = ReplySerializer(many=True, read_only=True)

    class Meta:
        model = Comment
        fields = ('id', 'user', 'body', 'is_deleted', 'created_at', 'replies')
        read_only_fields = fields


class CommentCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Comment
        fields = ('id', 'body', 'parent')

    def validate_parent(self, value):
        if value and value.parent is not None:
            raise serializers.ValidationError('Replies can only be one level deep.')
        if value and value.is_deleted:
            raise serializers.ValidationError('Cannot reply to a deleted comment.')
        return value

    def validate_body(self, value):
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError('Comment cannot be empty.')
        if len(stripped) > 2000:
            raise serializers.ValidationError('Comment too long (max 2000 characters).')
        return stripped


class CommentEditSerializer(serializers.ModelSerializer):
    class Meta:
        model = Comment
        fields = ('body',)

    def validate_body(self, value):
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError('Comment cannot be empty.')
        if len(stripped) > 2000:
            raise serializers.ValidationError('Comment too long (max 2000 characters).')
        return stripped


class NotificationSerializer(serializers.ModelSerializer):
    article_id = serializers.IntegerField(source='article.id', read_only=True)
    article_title = serializers.CharField(source='article.title', read_only=True)

    class Meta:
        model = Notification
        fields = ('id', 'type', 'article_id', 'article_title', 'read', 'created_at')
        read_only_fields = fields


class InlineImageListSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    uploaded_by = serializers.StringRelatedField()

    class Meta:
        model = InlineImage
        fields = ['id', 'url', 'uploaded_by', 'created_at']

    def get_url(self, obj):
        request = self.context.get('request')
        return request.build_absolute_uri(obj.image.url)
