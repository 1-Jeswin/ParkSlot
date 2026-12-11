from shared.storage import next_id, now_str, read_collection, storage_transaction


def set_favorite(user_id: int, facility_id: int, favorite: bool = True) -> bool:
    with storage_transaction() as tx:
        if not any(u.get("user_id") == user_id for u in tx.get("users")):
            raise ValueError("User account not found.")
        if not any(f.get("facility_id") == facility_id for f in tx.get("facilities")):
            raise ValueError("Parking facility not found.")

        favorites = tx.get("favorites")
        existing = next(
            (f for f in favorites if f.get("user_id") == user_id and f.get("facility_id") == facility_id),
            None,
        )
        if favorite and not existing:
            favorites.append({
                "favorite_id": next_id(favorites, "favorite_id"),
                "user_id": user_id,
                "facility_id": facility_id,
                "created_at": now_str(),
            })
            tx.mark_dirty("favorites")
        elif not favorite and existing:
            favorites.remove(existing)
            tx.mark_dirty("favorites")
        tx.commit()
    return favorite


def get_favorites(user_id: int) -> list[dict]:
    favorite_ids = {
        row.get("facility_id")
        for row in read_collection("favorites")
        if row.get("user_id") == user_id
    }
    return [f for f in read_collection("facilities") if f.get("facility_id") in favorite_ids]


def submit_review(user_id: int, booking_id: int, rating: int, comment: str) -> int:
    if type(rating) is not int or not 1 <= rating <= 5:
        raise ValueError("Rating must be a whole number from 1 to 5.")
    text = (comment or "").strip()
    if len(text) > 1000:
        raise ValueError("Review must be 1000 characters or fewer.")

    with storage_transaction() as tx:
        booking = next(
            (b for b in tx.get("bookings")
             if b.get("booking_id") == booking_id and b.get("user_id") == user_id),
            None,
        )
        if not booking or booking.get("booking_status") != "Completed":
            raise ValueError("A completed booking is required to review a facility.")
        slot = next((s for s in tx.get("parking_slots") if s.get("slot_id") == booking.get("slot_id")), None)
        if not slot:
            raise ValueError("Parking slot not found.")

        reviews = tx.get("reviews")
        existing = next((r for r in reviews if r.get("booking_id") == booking_id), None)
        if existing:
            existing.update({"rating": rating, "comment": text, "updated_at": now_str()})
            review_id = existing["review_id"]
        else:
            review_id = next_id(reviews, "review_id")
            reviews.append({
                "review_id": review_id,
                "booking_id": booking_id,
                "user_id": user_id,
                "facility_id": slot["facility_id"],
                "rating": rating,
                "comment": text,
                "created_at": now_str(),
            })
        tx.mark_dirty("reviews")
        tx.commit()
    return review_id


def get_facility_rating(facility_id: int) -> tuple[float, int]:
    ratings = [
        int(r.get("rating", 0))
        for r in read_collection("reviews")
        if r.get("facility_id") == facility_id
    ]
    return (round(sum(ratings) / len(ratings), 1), len(ratings)) if ratings else (0.0, 0)


def submit_complaint(user_id: int, subject: str, message: str, booking_id: int = None) -> int:
    subject = (subject or "").strip()
    message = (message or "").strip()
    if not subject or not message:
        raise ValueError("Complaint subject and details are required.")
    if len(subject) > 120 or len(message) > 2000:
        raise ValueError("Complaint subject or details exceed the allowed length.")

    with storage_transaction() as tx:
        if not any(u.get("user_id") == user_id for u in tx.get("users")):
            raise ValueError("User account not found.")
        if booking_id is not None and not any(
            b.get("booking_id") == booking_id and b.get("user_id") == user_id
            for b in tx.get("bookings")
        ):
            raise ValueError("The selected booking does not belong to this user.")
        complaints = tx.get("complaints")
        complaint_id = next_id(complaints, "complaint_id")
        complaints.append({
            "complaint_id": complaint_id,
            "user_id": user_id,
            "booking_id": booking_id,
            "subject": subject,
            "message": message,
            "status": "Open",
            "admin_response": "",
            "created_at": now_str(),
            "updated_at": now_str(),
        })
        tx.mark_dirty("complaints")
        tx.commit()
    return complaint_id


def update_complaint(complaint_id: int, status: str, response: str) -> None:
    if status not in ("Open", "In Progress", "Resolved", "Rejected"):
        raise ValueError("Invalid complaint status.")
    response = (response or "").strip()
    if len(response) > 2000:
        raise ValueError("Admin response must be 2000 characters or fewer.")

    with storage_transaction() as tx:
        complaints = tx.get("complaints")
        complaint = next((c for c in complaints if c.get("complaint_id") == complaint_id), None)
        if not complaint:
            raise ValueError("Complaint not found.")
        complaint["status"] = status
        complaint["admin_response"] = response
        complaint["updated_at"] = now_str()
        tx.mark_dirty("complaints")
        tx.commit()
