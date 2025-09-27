from flask import Flask, render_template, request, redirect, url_for, session, flash
from flask import send_file
from werkzeug.utils import secure_filename
import os
from datetime import datetime
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from models import db, User, Product, Bid, ChatMessage, Notification
import io
try:
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import A4
    HAS_REPORTLAB = True
except Exception:
    HAS_REPORTLAB = False
from PIL import Image

app = Flask(__name__)
app.secret_key = "supersecretkey"

UPLOAD_FOLDER = 'static/uploads/'
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
os.makedirs(app.instance_path, exist_ok=True)
# Build an absolute, Windows-safe SQLite URI
abs_db_path = os.path.abspath(os.path.join(app.instance_path, 'market.db'))
sqlite_uri = 'sqlite:///' + abs_db_path.replace('\\', '/')
app.config['SQLALCHEMY_DATABASE_URI'] = sqlite_uri
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Flask-Login setup
login_manager = LoginManager()
login_manager.login_view = 'login'
login_manager.init_app(app)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ---------------- Home ----------------
@app.route('/')
def home():
    # If an admin is logged in, do not show Home; redirect them to Admin Dashboard
    if session.get('is_admin'):
        return redirect(url_for('admin_dashboard'))
    all_products = [p.to_template() for p in Product.query.order_by(Product.created_at.desc()).all()]
    return render_template('home.html', products=all_products)

# ---------------- About ----------------
@app.route('/about')
def about():
    return render_template('about.html')

# ---------------- Register ----------------
@app.route('/register', methods=['GET','POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        if User.query.filter_by(username=username).first():
            flash("Username already exists")
        else:
            u = User(username=username, is_admin=False)
            u.set_password(password)
            db.session.add(u)
            flash("Registration successful! Please login.")
            return redirect(url_for('login'))
    return render_template('register.html')

# ---------------- Login ----------------
@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            session['username'] = user.username
            session['is_admin'] = user.is_admin
            flash(f"Welcome, {username}!")
            # If an admin logs in via the normal login form, send them to the admin dashboard
            if user.is_admin:
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('home'))
        else:
            flash("Invalid username or password")
    return render_template('login.html')
# ---------------- Logout ----------------
@app.route('/logout')
def logout():
    logout_user()
    session.clear()
    return redirect(url_for('home'))

# ---------------- Admin Login ----------------
@app.route('/admin_login', methods=['GET','POST'])
def admin_login():
    if request.method=='POST':
        username = request.form['username']
        password = request.form['password']
        user = User.query.filter_by(username=username, is_admin=True).first()
        if user and user.check_password(password):
            login_user(user)
            session['username'] = user.username
            session['is_admin'] = True
            flash("Admin logged in")
            return redirect(url_for('admin_dashboard'))
        else:
            flash("Invalid admin credentials")
    return render_template('admin_login.html')

# ---------------- Notifications ----------------
@app.route('/notifications')
@login_required
def notification_page():
    user_notifications = [n.to_template() for n in Notification.query.filter_by(username=current_user.username).order_by(Notification.created_at.desc()).all()]
    return render_template('notifications.html', notifications=user_notifications)

# ---------------- Sell Product ----------------
@app.route('/sell', methods=['GET','POST'])
@login_required
def sell():
    if request.method=='POST':
        name = request.form.get('name', '').strip()
        desc = request.form['description']
        price = request.form['price']
        images = request.files.getlist('images')
        image_filenames = []
        # Simple quality checks
        MIN_W, MIN_H = 600, 600
        ACCEPTED_FORMATS = {"JPEG", "JPG", "PNG"}
        rejected = []
        accepted_original_names = []
        # Require that the user provides at least 5 images
        if len([f for f in images if getattr(f, 'filename', '')]) < 5:
            flash("Please upload at least 5 images.")
            return redirect(url_for('sell'))

        # Use a temp product id-like prefix using time to avoid collision; only accept up to 5
        for img in images[:5]:
            if not img or not img.filename:
                continue
            try:
                # Inspect image in-memory
                img.stream.seek(0)
                with Image.open(img.stream) as im:
                    fmt = (im.format or '').upper()
                    width, height = im.size
                    if fmt not in ACCEPTED_FORMATS:
                        rejected.append(f"{img.filename}: unsupported format {fmt}")
                        continue
                    if width < MIN_W or height < MIN_H:
                        rejected.append(f"{img.filename}: too small ({width}x{height}), minimum {MIN_W}x{MIN_H}")
                        continue
                # save accepted image
                img.stream.seek(0)
                filename = f"{int(datetime.utcnow().timestamp())}_{secure_filename(img.filename)}"
                img.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                image_filenames.append(filename)
                accepted_original_names.append(os.path.splitext(os.path.basename(img.filename))[0])
            except Exception:
                rejected.append(f"{img.filename}: not a valid image")

        # Enforce a minimum of 5 accepted images after validation
        if len(image_filenames) < 5:
            if rejected:
                flash("Some images were rejected due to quality issues:")
                for r in rejected:
                    flash(r)
            flash("Please ensure at least 5 valid images are uploaded.")
            # Remove any saved files for partial uploads? In this simple app we keep them; ideally clean up.
            return redirect(url_for('sell'))

        # Auto-suggest product name from first accepted image filename if name is blank
        if not name:
            base = accepted_original_names[0]
            # remove leading digits/underscores and split on non-alphas
            cleaned = ''.join([ch if ch.isalnum() or ch == ' ' else ' ' for ch in base])
            cleaned = cleaned.strip().replace('_', ' ').replace('-', ' ')
            name = cleaned.title() or 'Product'
        prod = Product(
            name=name,
            description=desc,
            price=float(price),
            seller_username=current_user.username,
        )
        prod.images = image_filenames
        db.session.add(prod)
        # notify all admins
        for admin in User.query.filter_by(is_admin=True).all():
            db.session.add(Notification(username=admin.username, content=f"New product listed: {name} by {current_user.username}"))
        db.session.commit()
        if rejected:
            flash("Product listed with some images skipped due to quality:")
            for r in rejected:
                flash(r)
        else:
            flash("Product listed successfully!")
        return redirect(url_for('home'))
    return render_template('sell.html')

# ---------------- Buy List ----------------
@app.route('/buy_list')
def buy_list():
    products_q = Product.query.order_by(Product.created_at.desc()).all()
    all_products = [p.to_template() for p in products_q]
    user_bid_map = {}
    if current_user.is_authenticated:
        # Get the highest bid per product for this user
        for p in products_q:
            ub = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
            if ub:
                user_bid_map[p.id] = ub.amount
    return render_template('buy_list.html', products=all_products, user_bid_map=user_bid_map)

# ---------------- Search ----------------
@app.route('/search')
def search():
    q = request.args.get('q', '').strip()
    products_q = Product.query
    if q:
        like = f"%{q}%"
        products_q = products_q.filter(
            db.or_(Product.name.ilike(like), Product.description.ilike(like))
        )
    # Only show currently available (not sold)
    products_q = products_q.filter(Product.sold_to_username.is_(None)).order_by(Product.created_at.desc()).all()
    products_list = [p.to_template() for p in products_q]

    user_bid_map = {}
    if current_user.is_authenticated:
        for p in products_q:
            ub = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
            if ub:
                user_bid_map[p.id] = ub.amount

    return render_template('search_results.html', q=q, products=products_list, user_bid_map=user_bid_map)

# ---------------- Product Detail ----------------
@app.route('/product/<int:product_id>')
def product_detail(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    user_bid_amount = None
    if current_user.is_authenticated:
        ub = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
        if ub:
            user_bid_amount = ub.amount
    return render_template('product_detail.html', product=p.to_template(), user_bid_amount=user_bid_amount)

# ---------------- Buy / Place Bid ----------------
@app.route('/buy/<int:product_id>', methods=['POST'])
@login_required
def buy(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    bid_amount = float(request.form['bid'])
    # New rule: require bids to be at least the base product price.
    if bid_amount < p.price:
        flash(f"Your bid must be at least the base price â‚¹{p.price}")
        return redirect(url_for('product_detail', product_id=product_id))
    b = Bid(product_id=p.id, buyer_username=current_user.username, amount=bid_amount)
    db.session.add(b)
    db.session.add(Notification(username=p.seller_username, content=f"{current_user.username} placed a bid of â‚¹{bid_amount} on {p.name}"))
    db.session.commit()
    flash("Bid placed successfully!")
    return redirect(url_for('product_detail', product_id=product_id))

# ---------------- Accept Bid ----------------
@app.route('/accept_bid/<int:product_id>/<buyer>')
@login_required
def accept_bid(product_id, buyer):
    p = Product.query.get(product_id)
    if not p:
        flash("Product not found")
        return redirect(url_for('seller_dashboard'))
    if current_user.username != p.seller_username:
        flash("Unauthorized")
        return redirect(url_for('seller_dashboard'))
    p.sold_to_username = buyer
    db.session.commit()
    flash(f"Product sold to {buyer}. Buyer can now pay.")
    return redirect(url_for('seller_dashboard'))

# ---------------- Seller Dashboard ----------------
@app.route('/seller_dashboard')
<<<<<<< HEAD
@login_required
def seller_dashboard():
    username = current_user.username
    seller_products_q = Product.query.filter_by(seller_username=username).order_by(Product.created_at.desc()).all()
    seller_products = [p.to_template() for p in seller_products_q]
    total_products = len(seller_products)
    sold_products = len([p for p in seller_products if p['sold_to']])
    pending_bids = 0
    for p in seller_products_q:
        if not p.sold_to_username:
            pending_bids += p.bids.count()

    return render_template(
        'seller_dashboard.html',
        products=seller_products,
        total_products=total_products,
        sold_products=sold_products,
        pending_bids=pending_bids
    )

# ---------------- Chat ----------------
@app.route('/chat/<buyer>/<seller>', methods=['GET','POST'])
@login_required
def chat(buyer, seller):
    a, b = ChatMessage.key_for(buyer, seller)
    if request.method=='POST':
        msg = request.form['message']
        db.session.add(ChatMessage(user_a=a, user_b=b, sender=current_user.username, message=msg))
        db.session.commit()
    msgs = ChatMessage.query.filter_by(user_a=a, user_b=b).order_by(ChatMessage.created_at.asc()).all()
    chat_messages = [m.to_template(current_user=current_user) for m in msgs]
    return render_template('chat.html', chat_messages=chat_messages, buyer=buyer, seller=seller)

=======
@login_required
def seller_dashboard():
    username = current_user.username
    seller_products_q = Product.query.filter_by(seller_username=username).order_by(Product.created_at.desc()).all()
    seller_products = [p.to_template() for p in seller_products_q]
    total_products = len(seller_products)
    sold_products = len([p for p in seller_products if p['sold_to']])
    pending_bids = 0
    for p in seller_products_q:
        if not p.sold_to_username:
            pending_bids += p.bids.count()

    return render_template(
        'seller_dashboard.html',
        products=seller_products,
        total_products=total_products,
        sold_products=sold_products,
        pending_bids=pending_bids
    )

# ---------------- Chat ----------------
@app.route('/chat/<buyer>/<seller>', methods=['GET','POST'])
@login_required
def chat(buyer, seller):
    a, b = ChatMessage.key_for(buyer, seller)
    if request.method=='POST':
        msg = request.form['message']
        db.session.add(ChatMessage(user_a=a, user_b=b, sender=current_user.username, message=msg))
        db.session.commit()
    msgs = ChatMessage.query.filter_by(user_a=a, user_b=b).order_by(ChatMessage.created_at.asc()).all()
    chat_messages = [m.to_template(current_user=current_user) for m in msgs]
    return render_template('chat.html', chat_messages=chat_messages, buyer=buyer, seller=seller)

>>>>>>> 3534d9099df86d8e3d7c90c8743165a809469239
@app.route('/chats')
@login_required
def chats():
    # List all chat conversations for current user
    msgs = ChatMessage.query.filter(
        db.or_(ChatMessage.user_a == current_user.username, ChatMessage.user_b == current_user.username)
    ).order_by(ChatMessage.created_at.desc()).all()

    conversations = {}
    for m in msgs:
        # Determine the other participant
        if m.user_a == current_user.username:
            other = m.user_b
        elif m.user_b == current_user.username:
            other = m.user_a
        else:
            continue
        key = tuple(sorted([current_user.username, other]))
        if key not in conversations:
            conversations[key] = {
                'other_user': other,
                'last_message': getattr(m, 'message', ''),
                'last_time': m.created_at.strftime('%Y-%m-%d %H:%M') if hasattr(m, 'created_at') else ''
            }

    conv_list = list(conversations.values())
    return render_template('chats.html', conversations=conv_list)
<<<<<<< HEAD
# ---------------- Payment ----------------
@app.route('/payment/<int:product_id>', methods=['GET','POST'])
@login_required
def payment(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if current_user.username != p.sold_to_username:
        flash("Only the winning buyer can access this page")
        return redirect(url_for('home'))
    # Compute the winning buyer's bid amount (highest bid placed by this buyer on this product)
    buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
    winning_bid_amount = buyer_bid.amount if buyer_bid else p.price
    if request.method == 'POST':
        # Collect buyer info
        buyer_name = request.form.get('buyer_name', '').strip()
        buyer_email = request.form.get('buyer_email', '').strip()
        buyer_phone = request.form.get('buyer_phone', '').strip()
        address = request.form.get('address', '').strip()
        city = request.form.get('city', '').strip()
        pincode = request.form.get('pincode', '').strip()
        payment_method = request.form.get('payment_method', '').strip()

        # Minimal validation
        if not buyer_name or not buyer_phone or not address or not city or not pincode:
            flash("Please fill in all required fields (Name, Phone, Address, City, Pincode).")
            return redirect(url_for('payment', product_id=product_id))

        # In a real system, you would persist this info and process payment.
        flash("Payment successful! Generating your receipt...")
        return redirect(url_for('receipt', product_id=product_id))
    return render_template('payment.html', product=p.to_template(), winning_bid_amount=winning_bid_amount)

# ---------------- Payment Success + Receipt ----------------
@app.route('/payment_success/<int:product_id>')
@login_required
def payment_success(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if current_user.username != p.sold_to_username:
        flash("Only the winning buyer can access this page")
        return redirect(url_for('home'))
    buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
    winning_bid_amount = buyer_bid.amount if buyer_bid else p.price
    return render_template('payment_success.html', product=p.to_template(), winning_bid_amount=winning_bid_amount)


@app.route('/payment_dummy/<int:product_id>')
@login_required
def payment_dummy(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if current_user.username != p.sold_to_username:
        flash("Only the winning buyer can access this page")
        return redirect(url_for('home'))
    buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
    winning_bid_amount = buyer_bid.amount if buyer_bid else p.price
    return render_template('payment_dummy.html', product=p.to_template(), winning_bid_amount=winning_bid_amount)

@app.route('/receipt/<int:product_id>')
@login_required
def receipt(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if current_user.username != p.sold_to_username:
        flash("Only the winning buyer can download this receipt")
        return redirect(url_for('home'))
    # Determine original price and buyer's bid
    original_price = p.price
    buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
    winning_bid_amount = buyer_bid.amount if buyer_bid else p.price
    # Try PDF generation
    if HAS_REPORTLAB:
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=A4)
        width, height = A4
        y = height - 50
        c.setFont("Helvetica-Bold", 16)
        c.drawString(50, y, "Payment Receipt")
        y -= 30
        c.setFont("Helvetica", 12)
        c.drawString(50, y, f"Product: {p.name}")
        y -= 20
        c.drawString(50, y, f"Buyer: {current_user.username}")
        y -= 20
        c.drawString(50, y, f"Seller: {p.seller_username}")
        y -= 20
        c.drawString(50, y, f"Original Price: â‚¹{original_price}")
        y -= 20
        c.drawString(50, y, f"Bid Amount: â‚¹{winning_bid_amount}")
        y -= 20
        c.drawString(50, y, f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        c.showPage()
        c.save()
        buffer.seek(0)
        return send_file(buffer, as_attachment=True, download_name=f"receipt_{p.id}.pdf", mimetype='application/pdf')
    else:
        # Fallback: serve a simple text receipt
        content = (
            f"Receipt\n"
            f"Product: {p.name}\n"
            f"Buyer: {current_user.username}\n"
            f"Seller: {p.seller_username}\n"
            f"Original Price: â‚¹{original_price}\n"
            f"Bid Amount: â‚¹{winning_bid_amount}\n"
            f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        )
        return send_file(io.BytesIO(content.encode('utf-8')), as_attachment=True, download_name=f"receipt_{p.id}.txt", mimetype='text/plain')

=======
# ---------------- Payment ----------------
@app.route('/payment/<int:product_id>', methods=['GET','POST'])
@login_required
def payment(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if current_user.username != p.sold_to_username:
        flash("Only the winning buyer can access this page")
        return redirect(url_for('home'))
    # Compute the winning buyer's bid amount (highest bid placed by this buyer on this product)
    buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
    winning_bid_amount = buyer_bid.amount if buyer_bid else p.price
    if request.method == 'POST':
        # Collect buyer info
        buyer_name = request.form.get('buyer_name', '').strip()
        buyer_email = request.form.get('buyer_email', '').strip()
        buyer_phone = request.form.get('buyer_phone', '').strip()
        address = request.form.get('address', '').strip()
        city = request.form.get('city', '').strip()
        pincode = request.form.get('pincode', '').strip()
        payment_method = request.form.get('payment_method', '').strip()

        # Minimal validation
        if not buyer_name or not buyer_phone or not address or not city or not pincode:
            flash("Please fill in all required fields (Name, Phone, Address, City, Pincode).")
            return redirect(url_for('payment', product_id=product_id))

        # In a real system, you would persist this info and process payment.
        flash("Payment successful! Generating your receipt...")
        return redirect(url_for('receipt', product_id=product_id))
    return render_template('payment.html', product=p.to_template(), winning_bid_amount=winning_bid_amount)

# ---------------- Payment Success + Receipt ----------------
@app.route('/payment_success/<int:product_id>')
@login_required
def payment_success(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if current_user.username != p.sold_to_username:
        flash("Only the winning buyer can access this page")
        return redirect(url_for('home'))
    buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
    winning_bid_amount = buyer_bid.amount if buyer_bid else p.price
    return render_template('payment_success.html', product=p.to_template(), winning_bid_amount=winning_bid_amount)


@app.route('/payment_dummy/<int:product_id>')
@login_required
def payment_dummy(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if current_user.username != p.sold_to_username:
        flash("Only the winning buyer can access this page")
        return redirect(url_for('home'))
    buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
    winning_bid_amount = buyer_bid.amount if buyer_bid else p.price
    return render_template('payment_dummy.html', product=p.to_template(), winning_bid_amount=winning_bid_amount)

@app.route('/receipt/<int:product_id>')
@login_required
def receipt(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if current_user.username != p.sold_to_username:
        flash("Only the winning buyer can download this receipt")
        return redirect(url_for('home'))
    # Determine original price and buyer's bid
    original_price = p.price
    buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
    winning_bid_amount = buyer_bid.amount if buyer_bid else p.price
    # Try PDF generation
    if HAS_REPORTLAB:
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=A4)
        width, height = A4
        y = height - 50
        c.setFont("Helvetica-Bold", 16)
        c.drawString(50, y, "Payment Receipt")
        y -= 30
        c.setFont("Helvetica", 12)
        c.drawString(50, y, f"Product: {p.name}")
        y -= 20
        c.drawString(50, y, f"Buyer: {current_user.username}")
        y -= 20
        c.drawString(50, y, f"Seller: {p.seller_username}")
        y -= 20
        c.drawString(50, y, f"Original Price: â‚¹{original_price}")
        y -= 20
        c.drawString(50, y, f"Bid Amount: â‚¹{winning_bid_amount}")
        y -= 20
        c.drawString(50, y, f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        c.showPage()
        c.save()
        buffer.seek(0)
        return send_file(buffer, as_attachment=True, download_name=f"receipt_{p.id}.pdf", mimetype='application/pdf')
    else:
        # Fallback: serve a simple text receipt
        content = (
            f"Receipt\n"
            f"Product: {p.name}\n"
            f"Buyer: {current_user.username}\n"
            f"Seller: {p.seller_username}\n"
            f"Original Price: â‚¹{original_price}\n"
            f"Bid Amount: â‚¹{winning_bid_amount}\n"
            f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        )
        return send_file(io.BytesIO(content.encode('utf-8')), as_attachment=True, download_name=f"receipt_{p.id}.txt", mimetype='text/plain')

>>>>>>> 3534d9099df86d8e3d7c90c8743165a809469239
@app.route('/receipt_modern/<int:product_id>')
@login_required
def receipt_modern(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if current_user.username != p.sold_to_username:
        flash("Only the winning buyer can download this receipt")
        return redirect(url_for('home'))
    original_price = p.price
    buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=current_user.username).order_by(Bid.amount.desc()).first()
    winning_bid_amount = buyer_bid.amount if buyer_bid else p.price

    if HAS_REPORTLAB:
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=A4)
        width, height = A4
        # Header band
        c.setFillColorRGB(1, 0.34, 0.13)
        c.rect(0, height-80, width, 80, fill=True, stroke=False)
        c.setFillColorRGB(1,1,1)
        c.setFont("Helvetica-Bold", 22)
        c.drawString(40, height-50, "Re-Pazar - Receipt")
        # Receipt body card
        c.setFillColorRGB(1,1,1)
        c.setStrokeColorRGB(0.9,0.9,0.9)
        c.roundRect(36, height-380, width-72, 280, 12, fill=True, stroke=True)
        y = height - 120
        c.setFillColorRGB(0,0,0)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(50, y, "Order Summary")
        y -= 20
        c.setFont("Helvetica", 12)
        c.drawString(50, y, f"Product: {p.name}")
        y -= 18
        c.drawString(50, y, f"Buyer: {current_user.username}")
        y -= 18
        c.drawString(50, y, f"Seller: {p.seller_username}")
        y -= 18
        c.drawString(50, y, f"Original Price: ₹{original_price}")
        y -= 18
        c.drawString(50, y, f"Winning Bid: ₹{winning_bid_amount}")
        y -= 18
        c.drawString(50, y, f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        c.setFont("Helvetica-Oblique", 10)
        c.setFillColorRGB(0.4,0.4,0.4)
        c.drawString(50, 40, "Thank you for shopping with Re-Pazar")
        c.showPage()
        c.save()
        buffer.seek(0)
        return send_file(buffer, as_attachment=True, download_name=f"receipt_modern_{p.id}.pdf", mimetype='application/pdf')
    else:
        return render_template('receipt_html.html', product=p.to_template(), original_price=original_price, winning_bid_amount=winning_bid_amount)
@app.route('/seller_receipt/<int:product_id>')
@login_required
def seller_receipt(product_id):
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    # Only the seller can view this receipt
    if current_user.username != p.seller_username:
        flash("Only the seller can access this receipt")
        return redirect(url_for('seller_dashboard'))

    original_price = p.price
    buyer_username = p.sold_to_username
    # Determine winning bid amount from the sold buyer (if any)
    winning_bid_amount = original_price
    if buyer_username:
        buyer_bid = Bid.query.filter_by(product_id=p.id, buyer_username=buyer_username).order_by(Bid.amount.desc()).first()
        if buyer_bid:
            winning_bid_amount = buyer_bid.amount

    if HAS_REPORTLAB:
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=A4)
        width, height = A4
        y = height - 50
        c.setFont("Helvetica-Bold", 16)
        c.drawString(50, y, "Payment Receipt (Seller Copy)")
        y -= 30
        c.setFont("Helvetica", 12)
        c.drawString(50, y, f"Product: {p.name}")
        y -= 20
        c.drawString(50, y, f"Buyer: {buyer_username or '-'}")
        y -= 20
        c.drawString(50, y, f"Seller: {p.seller_username}")
        y -= 20
        c.drawString(50, y, f"Original Price: ₹{original_price}")
        y -= 20
        c.drawString(50, y, f"Winning Bid: ₹{winning_bid_amount}")
        y -= 20
        c.drawString(50, y, f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        c.showPage()
        c.save()
        buffer.seek(0)
        return send_file(buffer, as_attachment=True, download_name=f"seller_receipt_{p.id}.pdf", mimetype='application/pdf')
    else:
        # Text fallback
        content = (
            f"Seller Receipt\n"
            f"Product: {p.name}\n"
            f"Buyer: {buyer_username or '-'}\n"
            f"Seller: {p.seller_username}\n"
            f"Original Price: ₹{original_price}\n"
            f"Winning Bid: ₹{winning_bid_amount}\n"
            f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        )
        return send_file(io.BytesIO(content.encode('utf-8')), as_attachment=True, download_name=f"seller_receipt_{p.id}.txt", mimetype='text/plain')
<<<<<<< HEAD
# ---------------- Admin Dashboard ----------------
@app.route('/admin')
def admin_dashboard():
    if not session.get('is_admin'):
        flash("Admin login required")
        return redirect(url_for('admin_login'))
    all_products = [p.to_template() for p in Product.query.order_by(Product.created_at.desc()).all()]
    admin_notes = [n.to_template() for n in Notification.query.filter_by(username=session.get('username')).order_by(Notification.created_at.desc()).all()]
    return render_template('admin_dashboard.html', products=all_products, notifications=admin_notes)

# ---------------- Admin Edit ----------------
@app.route('/admin_edit/<int:product_id>', methods=['GET','POST'])
def admin_edit(product_id):
    if not session.get('is_admin'):
        flash("Admin login required")
        return redirect(url_for('admin_login'))
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if request.method=='POST':
        p.name = request.form['name']
        p.description = request.form['description']
        p.price = float(request.form['price'])
        db.session.commit()
        flash("Product updated successfully")
        return redirect(url_for('admin_dashboard'))
    return render_template('admin_edit.html', product=p.to_template())

# ---------------- Admin Delete ----------------
@app.route('/admin_delete/<int:product_id>')
def admin_delete(product_id):
    if not session.get('is_admin'):
        flash("Admin login required")
        return redirect(url_for('admin_login'))
    p = Product.query.get(product_id)
    if p:
        db.session.delete(p)
        db.session.commit()
    flash("Product deleted")
    return redirect(url_for('admin_dashboard'))

# ---------------- Main ----------------
if __name__ == '__main__':
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    # init db
    with app.app_context():
        db.init_app(app)
        db.create_all()
        # seed admin if not exists
        if not User.query.filter_by(username='admin').first():
            admin = User(username='admin', is_admin=True)
            admin.set_password('admin')
            db.session.add(admin)
            db.session.commit()
    app.run(debug=True)



=======
# ---------------- Admin Dashboard ----------------
@app.route('/admin')
def admin_dashboard():
    if not session.get('is_admin'):
        flash("Admin login required")
        return redirect(url_for('admin_login'))
    all_products = [p.to_template() for p in Product.query.order_by(Product.created_at.desc()).all()]
    admin_notes = [n.to_template() for n in Notification.query.filter_by(username=session.get('username')).order_by(Notification.created_at.desc()).all()]
    return render_template('admin_dashboard.html', products=all_products, notifications=admin_notes)

# ---------------- Admin Edit ----------------
@app.route('/admin_edit/<int:product_id>', methods=['GET','POST'])
def admin_edit(product_id):
    if not session.get('is_admin'):
        flash("Admin login required")
        return redirect(url_for('admin_login'))
    p = Product.query.get(product_id)
    if not p:
        return render_template('error.html', message="Product not found")
    if request.method=='POST':
        p.name = request.form['name']
        p.description = request.form['description']
        p.price = float(request.form['price'])
        db.session.commit()
        flash("Product updated successfully")
        return redirect(url_for('admin_dashboard'))
    return render_template('admin_edit.html', product=p.to_template())

# ---------------- Admin Delete ----------------
@app.route('/admin_delete/<int:product_id>')
def admin_delete(product_id):
    if not session.get('is_admin'):
        flash("Admin login required")
        return redirect(url_for('admin_login'))
    p = Product.query.get(product_id)
    if p:
        db.session.delete(p)
        db.session.commit()
    flash("Product deleted")
    return redirect(url_for('admin_dashboard'))

# ---------------- Main ----------------
if __name__ == '__main__':
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    # init db
    with app.app_context():
        db.init_app(app)
        db.create_all()
        # seed admin if not exists
        if not User.query.filter_by(username='admin').first():
            admin = User(username='admin', is_admin=True)
            admin.set_password('admin')
            db.session.add(admin)
            db.session.commit()
    app.run(debug=True)



>>>>>>> 3534d9099df86d8e3d7c90c8743165a809469239
