import scrapy
from scrapy.http import FormRequest
from twocaptcha import TwoCaptcha
import base64
import time

class BasicSpider(scrapy.Spider):
    name = "basic"
    allowed_domains = ["epublic-access.riverside.courts.ca.gov"]
    start_urls = ["https://epublic-access.riverside.courts.ca.gov/public-portal/?q=user/login&destination=node/379"]
    login_email = 'anaskhanitsgood@gmail.com'
    login_password = 'hK3uDdGX*u@dkdV'
    twocaptcha_api_key = '73a739661daec73b0b518c4e8a7d1717'
    max_login_retries = 3
    login_attempts = 0
    start_case = 3145926
    end_case = 3145964
    
    def __init__(self, email=None, password=None, api_key=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        if email:
            self.login_email = email
        if password:
            self.login_password = password
        if api_key:
            self.twocaptcha_api_key = api_key
        
        self.solver = TwoCaptcha(self.twocaptcha_api_key)
        self.logger.info('='*70)
        self.logger.info('RIVERSIDE SUPERIOR COURT - CASE DATA EXTRACTOR')
        self.logger.info('='*70)
        self.logger.info(f'Login email: {self.login_email}')
        self.logger.info(f'2Captcha API: {self.twocaptcha_api_key[:8]}...')
        self.logger.info('='*70)
    
    def parse(self, response):
        form_build_id = response.css('input[name="form_build_id"]::attr(value)').get()
        form_id = response.css('input[name="form_id"]::attr(value)').get()
        captcha_sid = response.css('input[name="captcha_sid"]::attr(value)').get()
        captcha_token = response.css('input[name="captcha_token"]::attr(value)').get()
        
        self.logger.info(f'  Form Build ID: {form_build_id}')
        self.logger.info(f'  CAPTCHA SID: {captcha_sid}')
        
        if not captcha_sid:
            self.logger.error('ERROR: Could not find CAPTCHA SID on page')
            return
        
        captcha_img_url = response.css('img[alt="Image CAPTCHA"]::attr(src)').get()
        
        if not captcha_img_url:
            self.logger.error('ERROR: Could not find CAPTCHA image')
            return
        
        captcha_img_url = response.urljoin(captcha_img_url)
        self.logger.info(f'CAPTCHA URL: {captcha_img_url}')
        
        yield scrapy.Request(
            captcha_img_url,
            callback=self.solve_login_captcha,
            meta={
                'original_response': response,
                'form_build_id': form_build_id,
                'form_id': form_id,
                'captcha_sid': captcha_sid,
                'captcha_token': captcha_token,
                'cookiejar': 1
            },
            dont_filter=True
        )
    
    def solve_login_captcha(self, response):
        self.login_attempts += 1
        self.logger.info(f'sOLVING LOGIN CAPTCHA (Attempt {self.login_attempts}/{self.max_login_retries})')
        
        if self.login_attempts > self.max_login_retries:
            self.logger.error(f'Maximum login attempts ({self.max_login_retries}) reached. Stopping.')
            return
        
        original_response = response.meta['original_response']
        form_build_id = response.meta['form_build_id']
        form_id = response.meta['form_id']
        captcha_sid = response.meta['captcha_sid']
        captcha_token = response.meta['captcha_token']
        
        try:
            image_base64 = base64.b64encode(response.body).decode('utf-8')
            
            # Saveing CAPTCHA for debugging
            captcha_filename = f'login_captcha_attempt_{self.login_attempts}.png'
            with open(captcha_filename, 'wb') as f:
                f.write(response.body)
            self.logger.info(f'Saved CAPTCHA to {captcha_filename}')
            
            self.logger.info('Sending to 2Captcha service...')
            start_time = time.time()

            result = self.solver.normal(
                image_base64,
                minLength=8,
                maxLength=30, 
                phrase=1,
                caseSensitive=1,
                lang='en'
            )
            
            solve_time = time.time() - start_time
            captcha_text = result['code']
            captcha_id = result['captchaId']
            
            self.logger.info(f'Solution: "{captcha_text}"')
            
            yield from self.submit_login(
                original_response, captcha_text, captcha_id,
                form_build_id, form_id, captcha_sid, captcha_token
            )
            
        except Exception as e:
            self.logger.error(f'Error solving CAPTCHA: {e}')
            self.logger.info('Waiting 3 seconds before retry...')
            time.sleep(3)
            yield scrapy.Request(self.start_urls[0], callback=self.parse, dont_filter=True)
    
    def submit_login(self, response, captcha_text, captcha_id, 
                     form_build_id, form_id, captcha_sid, captcha_token):
        self.logger.info('SUBMITTING LOGIN')
        self.logger.info(f'  Email: {self.login_email}')
        self.logger.info(f'  CAPTCHA: "{captcha_text}"')
        self.logger.info(f'  CAPTCHA ID: {captcha_id}')
        
        form_action = response.css('form#user-login::attr(action)').get()
        form_url = response.urljoin(form_action) if form_action else response.url
        
        yield FormRequest(
            url=form_url,
            formdata={
                'name': self.login_email,
                'pass': self.login_password,
                'form_build_id': form_build_id,
                'form_id': form_id,
                'captcha_sid': captcha_sid,
                'captcha_token': captcha_token,
                'captcha_response': captcha_text,
                'op': 'Log in',
            },
            callback=self.after_login,
            meta={
                'cookiejar': 1,
                'captcha_id': captcha_id,
                'captcha_text': captcha_text,
            }
        )
    
    def after_login(self, response):
        self.logger.info('CHECKING LOGIN STATUS')
        
        captcha_id = response.meta.get('captcha_id')
        captcha_text = response.meta.get('captcha_text', 'unknown')
        
        login_success, error_msg = self.check_login_status(response)
        
        if login_success:
            self.logger.info('LOGIN SUCCESSFUL')
            self.logger.info(f'CAPTCHA "{captcha_text}" was CORRECT')
            
            try:
                self.solver.report(captcha_id, True)
                self.logger.info(f'Reported CAPTCHA {captcha_id} as CORRECT to 2Captcha')
            except Exception as e:
                self.logger.warning(f'Could not report good CAPTCHA: {e}')
            
            self.logger.info('='*70)
            self.logger.info('STARTING CASE SCRAPING')
            
            self.login_attempts = 0
            
            case_url = f"https://epublic-access.riverside.courts.ca.gov/public-portal/?q=node/385/{self.start_case}"
            yield scrapy.Request(
                case_url,
                callback=self.parse_case,
                meta={'cookiejar': 1, 'case_num': self.start_case},
            )
            
        else:
            self.logger.error('  ✗✗✗ LOGIN FAILED ✗✗✗')
            self.logger.error(f'  CAPTCHA "{captcha_text}" was INCORRECT or login credentials wrong')
            if error_msg:
                self.logger.error(f'  Reason: {error_msg}')
            
            # Reporting bad CAPTCHA to 2Captcha (get refund)
            try:
                self.solver.report(captcha_id, False)
                self.logger.info(f'  ✓ Reported CAPTCHA {captcha_id} as INCORRECT to 2Captcha - refund issued')
            except Exception as e:
                self.logger.warning(f'  Could not report bad CAPTCHA: {e}')
            
            if self.login_attempts < self.max_login_retries:
                self.logger.info(f'  Retrying login... ({self.login_attempts}/{self.max_login_retries})')
                time.sleep(2)
                yield scrapy.Request(self.start_urls[0], callback=self.parse, dont_filter=True)
            else:
                self.logger.error(f'Maximum retry attempts reached. Stopping.')
    
    def check_login_status(self, response):
        error_messages = response.css('div.messages.error::text, div.messages.error *::text').getall()
        if error_messages:
            error_text = ' '.join([msg.strip() for msg in error_messages if msg.strip()])
            self.logger.error(f'  Error messages found: {error_text}')
        
            if 'captcha' in error_text.lower() or 'verification' in error_text.lower():
                return (False, 'CAPTCHA verification failed')
            
            if 'username' in error_text.lower() or 'password' in error_text.lower() or 'unrecognized' in error_text.lower():
                return (False, 'Invalid username or password')
            
            return (False, error_text)
        
        if response.css('form#user-login').get():
            if 'user/login' in response.url:
                return (False, 'Still on login page - credentials or CAPTCHA incorrect')
        
        success_indicators = [
            response.css('a[href*="logout"]').get(), 
            response.css('ul.menu.nav.navbar-nav.secondary li.dropdown').get(),
            'user/login' not in response.url and 'Login' not in response.url.lower(),
        ]
        
        if any(success_indicators):
            return (True, None)
        
        return (False, 'Could not verify login success')
    
    def parse_case(self, response):
        case_num = response.meta['case_num']
        self.logger.info(f"Processing case number: {case_num}")

        case_id = response.css('td[style*="color: #CC0000; font-size:18px;"] b::text').get()

        if case_id:
            panel = response.xpath(
                "//a[.//span and contains(normalize-space(string(.//span)),'PARTIES')]/ancestor::div[contains(@class,'formPanel')][1]"
            )
            rows = panel.xpath(".//table[contains(@id,'tree_table')]/tbody/tr")

            parties = []
            for r in rows:
                name = " ".join(r.xpath(".//td[2]//text()").getall()).strip()
                role = " ".join(r.xpath(".//td[3]//text()").getall()).strip()
                if name:
                    parties.append((name, role))

            output = {
                'case_number': case_id.strip(),
                'filed_date': (response.xpath('//td[contains(text(), "Filed Date:")]/following-sibling::td[1]/text()').get() or "").strip(),
                'case_status': (response.xpath('//td[contains(text(), "Case Status:")]/following-sibling::td[1]/text()').get() or "").strip(),
                'description': (response.css('td[style*="text-align: center; font-size:18px;"]::text').get() or "").strip(),
                'case_type': (response.css('td[style*="text-align: center; overflow-wrap: normal;"] b::text').get() or "").strip(),
            }

            for idx, (n, s) in enumerate(parties, start=1):
                output[f'party_name{idx}'] = n
                output[f'party{idx}_role'] = s

            yield output
        else:
            self.logger.info(f"No valid page found for case number {case_num}")

        next_case = case_num + 1
        if next_case <= self.end_case:
            next_url = f"https://epublic-access.riverside.courts.ca.gov/public-portal/?q=node/385/{next_case}"
            yield scrapy.Request(url=next_url,callback=self.parse_case, meta={'cookiejar': 1, 'case_num': next_case})
        else:
            self.logger.info(f"Reached end of range ({self.end_case}). Stopping spider.")
