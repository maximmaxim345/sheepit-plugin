# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTIBILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.


import sys
import os
import json
import time
import requests.sessions
import requests.cookies
import html.parser
from requests_toolbelt.multipart import encoder


class NetworkException(Exception):
    pass


class LoginException(Exception):
    pass


class UploadException(Exception):
    pass


class Sheepit():
    """ Api for Managing your SheepIt Account
        and uploading Project """

    def __init__(self):
        self.domain = "www.sheepit-renderfarm.com"
        self.session = requests.session()

    def __del__(self):
        self.session.close()
        del self.session

    def login(self, username, password):
        """ This method try's logging in with the provided
            username and password

            For continuing a connection, please use import_session()
            Use logout() to logout

            Raises:
            NetworkError on a failed connection
            LoginError on a Wrong username and/or password """
        try:
            r = self.session.post(f"https://{self.domain}/user/authenticate",
                                  data={"login": username,
                                        "password": password,
                                        "do_login": "do_login",
                                        "timezone": "Europe/Berlin",
                                        "account_login": "account_login"},
                                  timeout=5)
        except requests.exceptions.Timeout:
            raise NetworkException("Timed out")
        except requests.exceptions.RequestException:
            raise NetworkException("Failed connecting to the sheepit server")
        if r.text != "OK":
            raise LoginException("Wrong Username and/or Password")
        return

    def logout(self):
        """ When run, this method will send a logout request to the Server
            Additionally all Cookies will be cleared

            Use login() to login

            Raises:
            NetworkError on a failed connection,
                cookies will still be cleared """
        try:
            self.session.get(
                f"https://{self.domain}/user/logout", timeout=5)
        except requests.exceptions.Timeout:
            raise NetworkException("Timed out")
        except requests.exceptions.RequestException:
            raise NetworkException("Failed connecting to the sheepit server")
        finally:
            try:
                self.session.cookies.clear(domain=self.domain)
            except KeyError:
                pass

    def get_profile_information(self, username):
        """ This methode returns a dict with the folowing profile attributes:
            "Projects created", "Frames ordered", "Rendered frames"
            "Accumulated render", "Rank", "Points", "Team" and "Registration"

            Raises:
            NetworkException on a failed connection """
        r = None
        try:
            r = self.session.get(
                f"https://{self.domain}/user/{username}/profile", timeout=5)
        except requests.exceptions.Timeout:
            raise NetworkException("Timed out")
        except requests.exceptions.RequestException:
            raise NetworkException("Failed connecting to the sheepit server")

        p = ProfileParser()
        p.feed(str(r.text))
        p.close()

        return p.data

    def upload_file(self, path_to_file, progress_callback):
        """ Uploads the selected file to the Server and returns its token

            progress_callback is called with the uploaded fraction
            Use get_project_form() and add_job() to add the uploaded project

            Raises:
            NetworkError on a failed connection
            LoginException if the session expired
            UploadException if the server rejected the file """
        with open(path_to_file, "rb") as f:
            form = encoder.MultipartEncoder({
                "addproject_archive": (os.path.split(path_to_file)[1], f, "application/octet-stream")
            })
            monitor = encoder.MultipartEncoderMonitor(
                form, lambda m: progress_callback(m.bytes_read / m.len))
            try:
                r = self.session.post(
                    f"https://{self.domain}/project/internal/upload",
                    data=monitor, headers={"Content-Type": monitor.content_type})
            except requests.exceptions.RequestException:
                raise NetworkException(
                    "Failed connecting to the sheepit server")
        if r.url.startswith(f"https://{self.domain}/user/signin"):
            raise LoginException("Please Log in")
        add_url = f"https://{self.domain}/project/add/"
        if not r.url.startswith(add_url):
            raise UploadException(page_text(r.text) or "Upload failed")
        return r.url[len(add_url):]

    def get_project_form(self, token):
        """ Waits until the server analysed the uploaded file
            and returns the parsed project settings form

            Raises:
            NetworkError on a failed connection
            UploadException if the file could not be analysed """
        while True:
            try:
                r = self.session.get(
                    f"https://{self.domain}/project/add_analyse/{token}", timeout=30)
            except requests.exceptions.RequestException:
                raise NetworkException("Failed connecting to the sheepit server")
            try:
                status = json.loads(r.text)["status"]
            except ValueError:
                break
            if status not in ("RETRY", "PROCESSING"):
                raise UploadException(f"Analysis failed: {status}")
            time.sleep(5)
        form = ProjectFormParser()
        form.feed(r.text)
        form.close()
        if "addproject_exe_0" not in form.values:
            raise UploadException(page_text(r.text) or "Analysis failed")
        return form

    def add_job(self, token, form, animation=True, gpu=False, public=True,
                mp4=False, anim_start_frame=None, anim_end_frame=None,
                anim_step_frame=None, still_frame=None, split_tiles=None):
        """ Adds the uploaded project and returns its url

            Use get_project_form() to get the form

            Raises:
            NetworkError on a failed connection
            UploadException if the server rejected the project """
        project_type = "animation" if animation else "singleframe"
        if project_type not in form.choices.get("addproject_change_type_0", []):
            raise UploadException(
                f"SheepIt! does not allow a {project_type} project for this file")
        compute_method = "8" if gpu else "1"
        if compute_method not in form.choices.get("compute_method", []):
            raise UploadException(
                f"SheepIt! does not allow {'GPU' if gpu else 'CPU'} rendering for this file")

        values = form.values
        if animation:
            start_frame = anim_start_frame
            end_frame = anim_end_frame
            step_frame = anim_step_frame
            split_samples = values.get(
                "addproject_split_animation_sample_range_value_0", "")
        else:
            start_frame = still_frame
            end_frame = 0
            step_frame = 1
            split_samples = values.get("addproject_split_sample_range_value_0", "")
        tiles = values.get("addproject_split_tiles_number_0", "")
        if animation and "addproject_split_tiles_number_0" in form.choices:
            tiles = split_tiles
        elif animation and split_tiles != "1":
            raise UploadException(
                "SheepIt! does not allow splitting frames for this file")

        settings = {
            "type": project_type,
            "compute_method": compute_method,
            "executable": values["addproject_exe_0"],
            "token": token,
            "public_render": "1" if public else "0",
            "public_thumbnail": "1" if "public_thumbnail" in form.checked else "0",
            "generate_mp4": "1" if animation and mp4 else "0",
            "start_frame": start_frame,
            "end_frame": end_frame,
            "step_frame": step_frame,
            "split_tiles": tiles,
            "split_samples": split_samples,
        }
        for name in ("engine", "denoising", "osl", "color_management",
                     "render_on_gpu_headless", "archive", "max_ram_optional",
                     "path", "framerate", "output_path", "width", "height",
                     "use_adaptive_sampling", "cycles_samples",
                     "samples_pixel", "image_extension"):
            settings[name] = values.get(f"addproject_{name}_0", "")

        try:
            r = self.session.post(
                f"https://{self.domain}/project/add_internal", data=settings)
        except requests.exceptions.RequestException:
            raise NetworkException("Failed connecting to the sheepit server")
        if not r.text.startswith("http"):
            raise UploadException(page_text(r.text) or "Adding the project failed")
        return r.text.strip()

    def import_session(self, dict):
        """ Imports all cookies from a dictionary

        Use export_session() to export """
        for name, value in dict.items():
            self.session.cookies.set_cookie(requests.cookies.create_cookie(
                domain=self.domain,
                name=name,
                value=value
            ))

    def export_session(self):
        """ Exports all cookies as a dictionary

        Use import_session() to import """
        cookies = dict()
        for cookie in self.session.cookies:
            if cookie.domain == self.domain:
                cookies[cookie.name] = cookie.value
        return cookies

    def is_logged_in(self):
        """ Returns True if logged in

            Raises:
            NetworkError on a failed connection """
        cookies = self.export_session()
        if not cookies:
            # Return if cookies empty
            return False
        try:
            r = self.session.get(
                f"https://{self.domain}/account.php?mode=login", timeout=5)
            # return True if redirected to main page
            return r.url == f"https://{self.domain}/"
        except requests.exceptions.RequestException:
            raise NetworkException("Failed connecting to the sheepit server")


class ProfileParser(html.parser.HTMLParser):
    """ Parses the account.php?mode=profile Page """

    def __init__(self):
        html.parser.HTMLParser.__init__(self)
        self.data = {
            "Projects created": None,
            "Frames ordered": None,
            "Rendered frames": None,
            "Accumulated render": None,
            "Rank": None,
            "Points": None,
            "Team": None,
            "Registration": None
        }
        self.in_dt = False
        self.in_dd = False
        self.dt_data = ""

    def handle_starttag(self, tag, attrs):
        # handle title in the description list:
        if tag == "dt":
            self.in_dt = True
        # handle data
        elif tag == "dd" and self.dt_data != "":
            self.in_dd = True

    def handle_data(self, data):
        # handle title in the description list:
        if self.in_dt:
            if data in self.data:
                self.dt_data = data
        # handle data
        elif self.in_dd:
            if data != "":
                self.data[self.dt_data] = data
                self.dt_data = ""
                self.in_dd = False

    def handle_endtag(self, tag):
        # handle title in the description list:
        if tag == "dt":
            self.in_dt = False
        # handle data
        if tag == "dd":
            self.in_dd = False
            self.dt_data = ""


class ProjectFormParser(html.parser.HTMLParser):
    """ Parses the project settings form shown after a file was analysed """

    def __init__(self):
        html.parser.HTMLParser.__init__(self)
        self.values = {}
        self.choices = {}
        self.checked = set()
        self.select_id = None

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag == "input" and attributes.get("type") == "radio":
            self.choices.setdefault(attributes.get("name"), []).append(
                attributes.get("value"))
        elif tag == "input" and "id" in attributes:
            self.values[attributes["id"]] = attributes.get("value", "")
            if "checked" in attributes:
                self.checked.add(attributes["id"])
        elif tag == "select":
            self.select_id = attributes.get("id")
            self.choices[self.select_id] = []
        elif tag == "option" and self.select_id:
            self.choices[self.select_id].append(attributes.get("value"))
            if "selected" in attributes or self.select_id not in self.values:
                self.values[self.select_id] = attributes.get("value")

    def handle_endtag(self, tag):
        if tag == "select":
            self.select_id = None


class TextParser(html.parser.HTMLParser):
    def __init__(self):
        html.parser.HTMLParser.__init__(self)
        self.parts = []
        self.skip = False

    def handle_starttag(self, tag, attributes):
        if tag in ("script", "style"):
            self.skip = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = False

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.parts.append(data.strip())


def page_text(page):
    parser = TextParser()
    parser.feed(page)
    parser.close()
    return " ".join(parser.parts)
