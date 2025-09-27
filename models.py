from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import UserMixin

# SQLAlchemy instance (to be initialized in app.py)
db = SQLAlchemy()


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)

    # Roles: buyer/seller both by default; could extend later

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f"<User {self.username}>"


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    price = db.Column(db.Float, nullable=False)
    images_csv = db.Column(db.Text, default="")  # comma-separated filenames
    seller_username = db.Column(db.String(80), db.ForeignKey('user.username'), nullable=False)
    sold_to_username = db.Column(db.String(80), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    bids = db.relationship('Bid', backref='product', cascade='all, delete-orphan', lazy='dynamic')

    @property
    def images(self):
        return [img for img in self.images_csv.split(',') if img]

    @images.setter
    def images(self, image_list):
        self.images_csv = ','.join(image_list or [])

    def highest_bid(self):
        top = self.bids.order_by(Bid.amount.desc()).first()
        return top.amount if top else 0

    def to_template(self):
        # shape data to match existing templates' expectations
        top = self.bids.order_by(Bid.amount.desc()).first()
        highest_bidder = top.buyer_username if top else None
        highest_bid = top.amount if top else None
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'price': self.price,
            'images': self.images,
            'seller': self.seller_username,
            'bids': [b.to_template() for b in self.bids.order_by(Bid.created_at.desc()).all()],
            'sold_to': self.sold_to_username,
            'highest_bidder': highest_bidder,
            'highest_bid': highest_bid,
        }


class Bid(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    buyer_username = db.Column(db.String(80), db.ForeignKey('user.username'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_template(self):
        return {
            'buyer': self.buyer_username,
            'bid': self.amount,
            'time': self.created_at.strftime("%Y-%m-%d %H:%M"),
        }


class ChatMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    # Store participants normalized (sorted lexicographically)
    user_a = db.Column(db.String(80), nullable=False)
    user_b = db.Column(db.String(80), nullable=False)
    sender = db.Column(db.String(80), nullable=False)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @staticmethod
    def key_for(u1: str, u2: str):
        a, b = sorted([u1, u2])
        return a, b

    def to_template(self, current_user=None):
        return {
            'sender': self.sender,
            'msg': self.message,
            'time': self.created_at.strftime("%H:%M"),
        }


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_template(self):
        return self.content
