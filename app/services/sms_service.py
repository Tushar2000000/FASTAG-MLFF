from app.utils.logger import logger

def send_sms(phone_number, message):

    logger.info("=" * 50)
    logger.info("SMS Notification")
    logger.info(f"To      : {phone_number}")
    logger.info(f"Message : {message}")
    logger.info("=" * 50)

    return True